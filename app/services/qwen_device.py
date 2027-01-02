"""The optional, pinned Windows backend for the desktop's Qwen only."""
from dataclasses import dataclass
from hashlib import file_digest, sha256
import re
import subprocess


LIBRARY = "funds-trace-vulkan.dll"
DIGEST = "22d0933e7a1b7f03cad2e3f9992b437b8af611a9fc12f1b98bb61fe4dc7247c4"
# The tested 24/33 split takes ~4.8 GiB including the 32k context.
# Keep space for the desktop, driver and transient graph allocations.
LAYERS = 24
# What a card must hold for each split, most layers first: (layers, total MiB, free MiB). Each split is a start of its
# own (`model_runtime._facts`), so a measurement at 24 layers never authorizes another one. Measured with b12548 on an
# RTX 3070 Ti Laptop, 32k context: 24 layers take 4817 MiB, 20 take 4172, 16 take 3542, 12 take 2912 and 8 take 2270;
# a long prompt takes no more. Too little free memory is no failed start: Windows moves a part to ordinary memory, and
# the same answer is written at about an eighth of the speed. These limits keep that from happening.
SPLITS = ((LAYERS, 7500, 6400), (20, 3500, 4900), (16, 3500, 4300), (12, 3500, 3750), (8, 3500, 3150))
_DEVICE = re.compile(r"\s*(Vulkan[0-9]+): (.+) \(([0-9]+) MiB, ([0-9]+) MiB free\)\s*")


@dataclass(frozen=True)
class Device:
    name: str
    identity: str
    layers: int = LAYERS

    def parameters(self, defaults):
        result = list(defaults)
        result[result.index("--device") + 1] = self.name
        result[result.index("--gpu-layers") + 1] = str(self.layers)
        return tuple(result)


def select(output):
    # A UMA adapter may advertise most of system RAM. Do not rank its
    # shared budget above dedicated VRAM or assume adapter zero is discrete.
    # Arc B3xx names an integrated adapter; the discrete ones are A3xx to A7xx and B5xx up.
    choices = []
    for line in output.splitlines():
        match = _DEVICE.fullmatch(line)
        if not match:
            continue
        device, description, total, available = match.groups()
        if not re.search(r"\b(?:NVIDIA (?:GeForce|RTX|Quadro|TITAN)|Radeon (?:RX|PRO W)|Intel\(R\) Arc\(TM\) (?:Pro )?(?:A\d|B[5-9]))", description, re.I):
            continue
        total, available = int(total), int(available)
        layers = next((layers for layers, size, free in SPLITS if total >= size and free <= available <= total), None)
        if layers:
            identity = sha256(f"{description}/{total}/{DIGEST}".encode()).hexdigest()
            choices.append((layers, available, device, identity))
    if choices:
        layers, _, name, identity = max(choices)
        return Device(name, identity, layers)
    return None


def probe(server, env, timeout):
    """No model, listener, network or user data. Probe failure leaves CPU available."""
    library = server.with_name(LIBRARY)
    try:
        if timeout <= 0 or not library.is_file() or library.resolve() != library:
            return None
        with library.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != DIGEST:
                return None
        listing = subprocess.run([str(server), "--offline", "--list-devices"], cwd=server.parent,
                                 env={**env, "GGML_BACKEND_PATH": str(library)}, timeout=min(6, timeout),
                                 creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if listing.returncode == 0 and len(listing.stdout) < 65536:
            return select(listing.stdout.decode("utf-8", "replace"))
    except (OSError, subprocess.SubprocessError):
        pass
    return None
