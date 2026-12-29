"""The optional, pinned Windows backend for the desktop's Qwen only."""
from dataclasses import dataclass
from hashlib import file_digest, sha256
import re
import subprocess

from .. import native


LIBRARY = "funds-trace-vulkan.dll"
DIGEST = "22d0933e7a1b7f03cad2e3f9992b437b8af611a9fc12f1b98bb61fe4dc7247c4"
# The tested 24/33 split takes ~4.8 GiB including the 32k context.
# Keep space for the desktop, driver and transient graph allocations.
LAYERS = 24
ALL_LAYERS = 33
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

    def supports(self, request):
        return (self.name, self.identity) == (request.name, request.identity) and self.layers >= request.layers


def _placement(total, available):
    # Retain the measured 8 GiB split. The larger class leaves >3 GiB
    # beyond the 24-layer footprint for the tail, output and transients.
    if available < 6400 or available > total or total < 7500:
        return 0
    return ALL_LAYERS if total >= 11264 and available >= 10240 else LAYERS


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
        if len(total) > 9 or len(available) > 9:
            continue
        place = native.core.qwen_layers if native.core else _placement
        layers = place(int(total), int(available))
        if layers:
            identity = sha256(f"{description}/{total}/{DIGEST}".encode()).hexdigest()
            choices.append((layers, int(available), device, identity))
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
