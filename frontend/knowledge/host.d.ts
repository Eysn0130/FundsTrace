// Classic FundsTrace scripts and Marked load before the isolated knowledge bundle.
declare module '*.css'
type CaseContext = {caseId: string | null, generation: number}
declare function caseContext(): CaseContext
declare function isCurrentCase(context: CaseContext, canvas: boolean): boolean
interface Window {
  FundsAppNavigation: {
    page: string
    show(name: string): boolean
    registerPage(name: string, view: {element: HTMLElement, shown: (active: boolean) => void}): void
  }
  FundsKnowledgeSaveDraft: () => Promise<boolean | 'held'>
  // Set by rail.mjs; the desk fills handlers when it loads.
  FTKB: {window: string, host: HTMLElement, handlers: {
    shown?: (active: boolean) => void, locate?: (caseId: string, target: object) => void,
    saveDraft?: () => Promise<boolean | 'held'>, settings?: {mount(seat: HTMLElement): () => void, searchEntries(): string[][]}
  }}
  FundsKnowledgeSettings: {mount(seat: HTMLElement): () => void, searchEntries(): string[][]}
  FundsAppearance: {openSettings(section: string): void}
  FundsFeedback: {notify(item:{scope:CaseContext,severity:string,title:string,dedupeKey:string}):unknown}
  FundsKnowledgeLocate: (caseId: string, event: MouseEvent) => void
  fundsWorkbenchReady: boolean
  marked: {Marked: new (options: object) => {lexer(value:string): any[]},parse(text: string, options: {async: false, gfm: boolean}): string, lexer(text: string, options?: {gfm: boolean}): any[]}
}
