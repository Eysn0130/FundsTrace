"""FT25 v1 Linux business observer for requests made before the review CLI exists.

Observe only our own synthetic measurement. No control of a model, parser,
tool, deadline, argument, scheduler, port, runtime or official application.
"""
import os
import sys

from ..engine import require

TOKEN="/tokenize"
CHAT="/v1/chat/completions"


def preliminary(delivery,runtime,role,port):
    # The gateway prechecks the prompt before starting host.run on Linux.
    worker=runtime._processes[role]
    require(worker.port==port and worker.alive() and worker.build=="b12548-f8caa5ea3" and
            delivery.linux_runtime.owns_loopback(port,worker.popen.pid),"wrong tokenizer process")
    args=worker.popen.args
    for flag,value in (("--gpu-layers","0"),("--device","none"),("--alias",role)):
        require(args.count(flag)==1 and args[args.index(flag)+1]==value,"not the approved worker")
    return dict(**delivery.proc(worker.popen.pid,delivery.linux_pins.SERVER),role=role,
                port=port,build=worker.build,pre_host=True)


def phase(route,active):
    require(route in ("/v1/systemone",CHAT,TOKEN),"unsupported request")
    if route==TOKEN and not active:
        return "pre_host"
    if route==CHAT:
        require(active,"unverified generation")
        return "official_chat"
    if route==TOKEN:
        return "official_tokenizer"
    require(not active,"review on a first judge")
    return "first"


def run(mode):
    from clock_v1 import replace
    from . import project_run,projection
    projection.boundary()
    require(mode in ("registered","pinned","reference"),"not a measurement")
    collect=project_run.measure_batch

    def observe(*args,**kwargs):
        # Import only after the application's isolated data binding.
        from . import delivery
        identify=delivery.process

        def record(runtime,provider,port,route):
            if route==TOKEN and provider.host.running is None:
                return preliminary(delivery,runtime,delivery.models.RECHECK,port)
            return identify(runtime,provider,port,route)

        with replace(delivery,"process",record):
            return collect(*args,**kwargs)

    with replace(project_run,"measure_batch",observe):
        project_run.run("measure",mode)


if __name__=="__main__":
    os.umask(0o077)
    stage,mode=sys.argv[1:]
    require(stage=="measure","measurement only")
    run(mode)
