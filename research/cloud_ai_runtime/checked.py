"""Read legacy receipts or a complete hash-pinned PID namespace result."""
from worker import check,decode,sha


def result(path,program):
    if path.is_file():
        return path.read_bytes(),None
    data=(path/'receipts').read_bytes()
    pin=decode((path/'pin').read_bytes())
    meter=decode((path/'meter').read_bytes())
    check(pin['program']==program and pin['meter']==meter and pin['receipts']==sha(data),'result pin')
    check(meter['exit']==meter['survivors']==0 and meter['samples']>0 and
          meter['sampled_tree_kib']>=meter['sampled_servers_kib']>0,'missing observation')
    if 'returncode' in pin:
        check(not (path/'failed').exists() and pin['returncode']==0 and
              pin['memory_events']['oom']==pin['memory_events']['oom_kill']==0,'failed workload')
    return data,pin
