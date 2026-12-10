import {seedCopy} from './seed-copy.js'
import React,{useState} from 'react'
import {presentationPolicyFor} from 'src/ui-chat/src/client/presentation-policy.ts'
import {createRoot} from 'react-dom/client'
import {UserContent} from 'src/ui-chat/src/client/chat/UserContent.tsx'
import {AssistantMarkdown} from 'src/ui-chat/src/client/chat/AssistantMarkdown.tsx'
import {TurnProcessNodeView} from 'src/ui-chat/src/client/chat/TurnProcessNodeView.tsx'
import {GenericToolCard} from 'src/ui-tool/src/client/tool/toolviews/GenericToolCard.tsx'
import mc from 'src/ui-chat/src/client/chat/MessageItem.module.css'
import * as chatCopy from 'src/ui-chat/src/client/locale.ts'
import * as toolCopy from 'src/ui-conversation/src/client/locales.ts'
import 'src/ui-theme/src/styles/design-platform.css'
import 'src/ui-theme/src/styles/base.css'
const locales = ['zh','en','ja','es','fr','de','ru','pt'] as const
type Locale = typeof locales[number]
function activeLocale(preference: string, browserLanguages: readonly string[]): Locale {
  for (const candidate of [preference, ...browserLanguages]) {
    if (!candidate) continue
    try {
      const primary = new Intl.Locale(candidate).language
      if (locales.includes(primary as Locale)) return primary as Locale
    } catch { /* Unrecognized language tags defer to the browser's remaining choices. */ }
  }
  return 'en'
}
function translate(locale: Locale) {
  return (key: string) => chatCopy[locale][key] ?? toolCopy[locale][key] ?? chatCopy.en[key] ?? toolCopy.en[key] ?? key
}
const Translation = React.createContext(translate('en'))
const noop=()=>null,dis=()=>{let [expanded,set]=useState(true);return {expanded,toggle:()=>set(!expanded)}}
function U({children}){const t=React.useContext(Translation);return <div className={mc.userRow}><UserContent content={{text:children,attachments:[],extraBlocks:[]}} renderFactorySlot={(k,v)=>v.text} t={t}/></div>}
function A({children}){const t=React.useContext(Translation);return <AssistantMarkdown blocks={[{kind:'text',text:children}]} streaming={false} useDisclosure={dis} renderSlot={noop} t={t}/>}
// All statements below belong to the disposable, synthetic demonstration.
function useClosedDisclosure() {
  const [expanded, set] = useState(false)
  return { expanded, toggle: () => set(value => !value) }
}

const WorkSteps = React.createContext(null)
function WitnessTurn({ turn, page, result, expanded = false, nextInput = true }) {
  const t = React.useContext(Translation)
  const policy = React.useContext(WorkSteps)
  const fold = policy?.foldCompletedTurns && (policy.collapseTiming === 'completion' || nextInput)
  const [open, setOpen] = useState(!fold)
  React.useEffect(()=>setOpen(!fold),[fold])
  const foldable = policy?.foldCompletedTurns ?? true
  const args = { page }
  const node = {
    data: { turn, toolCallCount: 1, messageCount: 1, subagentCount: 0 },
    location: { kind: 'turn', turn: {
      status: 'closed', start: { time: 0 },
      end: { time: 2000, data: { reason: { kind: 'complete' } } },
    } },
  }
  const block = {
    kind: 'tool-call', callId: 'witness-' + turn, call: { argsRaw: JSON.stringify(args) },
    args: { text: key => args[key], complete: key => key in args }, isError: false,
    content: [{ type: 'text', text: result }], output: result,
  }
  return <>
    <TurnProcessNodeView node={node} turnProcess={{ foldable, open, setOpen, hasContent: true }} t={t} />
    {(!foldable || open) && <GenericToolCard useDisclosure={expanded ? dis : useClosedDisclosure} toolName="read_source_witness"
      block={block} getFileTriggerProps={noop} t={t} />}
  </>
}

function ReviewHistory() {
  const page = [
    '合成材料：退款登记清单，第 1 页',
    '第 1 行｜01-02｜收款节点 2｜USD 0.20｜登记单号 DEMO-R01',
    '第 2 行｜01-06｜收款节点 6｜USD 0.20｜登记单号为空',
    '两行均未附支付机构回执。',
  ].join('\n')
  return <>
    <U>{seedCopy.review.compareRequest}</U>
    <A>{seedCopy.review.compareReply}</A>
    <U>{seedCopy.review.rowsRequest}</U>
    <WitnessTurn turn={3} page="REFUND-DEMO-01" result={page} />
    <A>{seedCopy.review.rowsReply}</A>
    <U>{seedCopy.review.handoffRequest}</U>
    <A>{seedCopy.review.handoffReply}</A>
    <U>{seedCopy.review.recordRequest}</U>
    <A>{seedCopy.review.recordReply}</A>
  </>
}
function App(){
 const seed=new URLSearchParams(location.search).get('seed');
 const [messages,setMessages]=useState([]);
 const [policy,setPolicy]=useState(null);
 const [language,setLanguage]=useState('');
 const browserLanguages=()=>navigator.languages?.length?navigator.languages:[navigator.language];
 const [languages,setLanguages]=useState(browserLanguages);
 const locale=activeLocale(language,languages);
 const t=React.useMemo(()=>translate(locale),[locale]);
 React.useEffect(()=>{document.documentElement.lang=locale==='zh'?'zh-CN':locale},[locale]);
 React.useEffect(()=>{
   const refresh=()=>setLanguages([...browserLanguages()]);
   window.addEventListener('languagechange',refresh);
   return ()=>window.removeEventListener('languagechange',refresh);
 },[]);
 React.useEffect(()=>{function receive(e){if(e.source!==parent||e.origin!==location.origin)return;
 if(e.data?.kind==='local-messages')setMessages(e.data.items);
 if(e.data?.kind==='work-step-preferences'){
   const {view,collapse,folded}=e.data;
   setLanguage(typeof e.data.language==='string'?e.data.language:'');
   setPolicy(['compact','standard','detailed','verbose'].includes(view)?presentationPolicyFor(view,collapse||'completion',folded||'all'):null);
 }}window.addEventListener('message',receive);parent.postMessage({kind:'dsh-ready'},location.origin);return()=>window.removeEventListener('message',receive)},[]);
 React.useEffect(()=>{if(messages.length)window.scrollTo(0,document.body.scrollHeight)},[messages]);
 return <Translation.Provider value={t}><WorkSteps.Provider value={policy}><main id="sample">{seed !== 'new' && <>
   <U>{seedCopy.usd.transferRequest}</U>
   <WitnessTurn turn={1} page="USD-01" expanded nextInput={seed === 'review' || messages.length > 0}
     result={'01-02  合成节点 0 → 合成节点 2  USD 0.20\n01-06  合成节点 0 → 合成节点 6  USD 0.20'} />
   <A>{seedCopy.usd.transferReply}</A>
   {seed === 'review' && <ReviewHistory />}
 </>}{messages.map((m,j)=><div className={mc.userRow} key={j} data-message-id={m.id}><UserContent content={{text:m.text,attachments:m.files.map(f=>({type:'file',file:{name:f.name,bytes:f.size}})),extraBlocks:[]}} renderFactorySlot={(k,v)=>v.text} t={t}/></div>)}</main></WorkSteps.Provider></Translation.Provider>}
function syncSurfaceTheme() {
  const theme=document.documentElement.dataset.ftTheme;
  if(theme==='light'||theme==='dark')document.body.toggleAttribute('data-ds-dark-theme',theme==='dark');
}
syncSurfaceTheme();
window.addEventListener('funds-appearance-change',syncSurfaceTheme);
createRoot(document.querySelector('#root')!).render(<App/>)
import {installIconSprite} from 'src/ui-theme/src/client/icon-sprite.ts'
installIconSprite({effect:f=>f(),on:()=>{}},undefined)
