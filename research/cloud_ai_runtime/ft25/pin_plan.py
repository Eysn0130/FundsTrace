"""Equal-width, process-level affinity test for the V9 two-copy workload."""
import json

from lane_plan import BASE, check, digest, encode, plan, waves

SOURCE = '814799d6533e9757c260e6f66fe9190500f9671a'
CANDIDATE = '95bf5ac626247a1c7e8fba2adc1110310cbce4c3dc83eb3317bec137176a9c16'
PLACEMENT = '7d8676ada7217ba0d123ae68bb4095d1ece530b4c80a0673b941e5120b78c26c'
DEVELOPMENT = '37ac18eb257923cfcfbef8dea661141355fd1f62f27fd2bcaf7bfb1c268fe197'
FROZEN = '254a62be7c922d61971e2a2da147e3747c63f980b06088bd21024f737e63f50d'
PROTOCOL = 'ft25-lane-placement/1'
CPU = [0,1,2,3,4]
GROUPS = [[0,1],[2,3],[4]]
MASKS = dict(ambient=[CPU,CPU,CPU], near0=[[4],[0],[1]], far0=[[4],[0],[2]],
             far1=[[4],[3],[1]], near1=[[4],[3],[2]])
MODES = ('serial','two',*MASKS)
SETS = ('development','fresh')


def pin(value):
    return digest((encode(value)+'\n').encode())


def fixed(name,value):
    raw=(BASE/'evidence'/(name+'.json')).read_bytes()
    check(digest(raw)==value,'prior reference')
    return json.loads(raw)


def sources():
    host=fixed('ft25_placement',PLACEMENT)['probes']
    for name,mask in (('packed',[0,1,2,3]),('spread',[0,1,2,4])):
        check(host[name]['layout']==dict(policy=name,allowed=CPU,domains=GROUPS,mask=mask),'layout')
    doc=fixed('ft25_lanes_development',DEVELOPMENT)
    spec=fixed('ft25_lanes_development_frozen',FROZEN)
    check(doc['commitment']==pin(spec)==FROZEN and spec['candidate']==SOURCE
          and spec['executable']==CANDIDATE and spec['family']=='development','reference')
    body=doc['summary']
    check(body['both_visits_exact_vs_first_serial']['two'] is True,'previous answers')
    prev=body['modes']
    rates,serial=(prev[k]['rates_per_visit'] for k in ('two','serial'))
    check(len(rates)==len(serial)==2 and rates[0]<serial[0] and rates[1]>serial[1],'order')
    check(prev['two']['cpu_s_per_both_correct'] < prev['serial']['cpu_s_per_both_correct']
          and prev['two']['host_verified_ms']['p95']>prev['serial']['host_verified_ms']['p95'],'prior')
    return dict(reference=serial,variable=rates)


def name(k):
    check(k in MODES,'policy')
    return 'serial' if k=='serial' else 'two'


def positions():
    return [k+'_a' for k in MODES]+[k+'_b' for k in reversed(MODES)]


def comparisons():
    pairs=[]
    for v in positions():
        role,visit=v.split('_')
        previous=['serial_a',role+'_a','serial_'+visit,'two_'+visit,'ambient_'+visit]
        if role.startswith('far'):
            previous.append('near'+role[-1]+'_'+visit)
        for a in previous:
            if a!=v and (a,v) not in pairs and (v,a) not in pairs:
                pairs.append((a,v))
    return pairs


def contract():
    old=plan()
    return dict(schema=PROTOCOL,prior=[PLACEMENT,DEVELOPMENT,FROZEN],binary=CANDIDATE,
                policy=MASKS,roles=['d1-2b','d3-nano','d3-nano'],cpu=CPU,cache_domains=GROUPS,
                waves=dict(development=waves(6),fresh=waves(3)),positions=positions(),
                controls={k:old['profiles'][k] for k in ('serial','two')},
                comparisons=comparisons(),offers=336,retries=0,clock_ms=180000,load_ms=120000,
                cpu_max=[400000,100000],memory_mib=16384,output_tokens=0,
                primary=['serial','two','ambient'],threshold_changes=0,
                require_both_mirrors=True,require_both_orders=True,adoption_authority=False)


def qualifies(modes,parity):
    """An exact, directional trigger for a separate confirmation set only."""
    def improves(k):
        candidate=modes[k]
        for base in ('serial','two','ambient'):
            prev=modes[base]
            if (not all(a>b for a,b in zip(candidate['rates_per_visit'],prev['rates_per_visit'],strict=True))
                or candidate['host_verified_ms']['p95']>prev['host_verified_ms']['p95']
                or candidate['cpu_s_per_both_correct']>=prev['cpu_s_per_both_correct']):
                return False
        return True
    check(set(modes)==set(parity)==set(MODES),'positions')
    for k,v in modes.items():
        if parity[k] is not True or v['pressure_events'] or not v['both_correct']:
            return []
        check(len(v['rates_per_visit'])==2 and v['offered']==v['completed']==48
              and v['host_verified_ms']['n']==48 and v['cpu_s_per_both_correct']>0,'cost')
    return [p for p in ('near','far') if all(improves(p+i) for i in ('0','1'))]


if __name__=='__main__':
    print(encode(dict(inputs=sources(),plan=pin(contract()),comparisons=len(comparisons()))))
