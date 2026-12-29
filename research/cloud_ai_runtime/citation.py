"""Original-page checks for synthetic archive conversations, outside inference."""
from dataclasses import dataclass
import re
from driver import binding
from worker import check,encode,sha

FIELDS={'shipment reference':'Basalt shipment reference ', 'packing slip':'Packing slip '}


def digest(text):
    return sha(text.encode('utf-8'))


@dataclass(frozen=True)
class Page:
    chat: str
    lookup: str
    archive: str
    source: str
    field: str
    start: int
    end: int
    value: str

    @classmethod
    def read(cls,chat,lookup,docs,field):
        check(chat['session']!=lookup['session'] and all(chat[k]==lookup[k] for k in
              ('case','edition','revision','canvas')) and chat['edition']>0,'unbound lookup')
        check(len(docs)==3 and all(t.startswith(f'R{i}: ') for i,t in enumerate(docs,1)),
              'archive missing or reordered')
        prefix=FIELDS[field]
        original=docs[0]
        check(original.count(prefix)==1,'ambiguous source')
        found=re.search(re.escape(prefix)+r'([A-Z]-[0-9]{3})\.(?: |$)',original)
        check(found,'missing reference')
        start,end=(len(original[:i].encode()) for i in found.span(1))
        return cls(binding(chat),binding(lookup),digest(encode(docs)),digest(original),field,
                   start,end,found[1])

    def verify(self,live_chat,live_lookup,docs,tool,answer):
        current=Page.read(live_chat,live_lookup,docs,self.field)
        check(current==self and tool['facts_sha256']==self.source
              and tool['name']=='read_source_witness','stale proof')
        raw=docs[0].encode()
        check(raw[self.start:self.end].decode()==self.value,'source offsets')
        return dict(verified=answer in (self.value+' [R1]',self.value+'[R1]'),
                    archive_sha=self.archive,page_sha=self.source,source_range=[self.start,self.end],
                    chat=self.chat,lookup=self.lookup,field=self.field,answer_sha=digest(answer))
