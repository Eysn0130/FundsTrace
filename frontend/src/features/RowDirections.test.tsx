import {fireEvent,render,screen,waitFor,within} from '@testing-library/react';
import {expect,it,vi} from 'vitest';
import type {ImportJob,ImportReviewPage,ImportReviewRecord,RowDirectionPage} from '../../../contracts/api-v1';
import type {FundsCaseClientV1} from '../panel/host';
import {ImportReview} from './ImportReview';
import {RowDirectionsDialog} from './RowDirections';

const NEXT='b'.repeat(32);
const record=(number:number,disposition:ImportReviewRecord['disposition'],row_direction?:ImportReviewRecord['row_direction']):ImportReviewRecord=>({record_no:number-1,source_row:number,member_path:'table.csv',record_key:`SYN-${number}`,
  disposition,reason_code:disposition==='imported'?'transaction_valid':'missing_direction',details:{},...(row_direction?{row_direction}:{}),flow_id:null,preview:null,original:[{column:1,header:'交易金额',value:'50.00',fields:['amount']}]});
const review=(source:string,items:ImportReviewRecord[]):ImportReviewPage=>({case_id:'1',source_id:source,member_path:'table.csv',view:'all',
  counts:{all:items.length,review:0,accepted:1},items,total:items.length,page:1,page_size:50,issue:null,original_error:null});
const job=(stage:ImportJob['stage'],error:string|null=null)=>({case_id:'1',import_id:NEXT,stage,done:0,total:0,message:'',result:null,error}) as unknown as ImportJob;
const listed=():RowDirectionPage=>({case_id:'1',page:1,page_size:50,total:2,items:[3,4].map(number=>({source_id:'a'.repeat(32),record_no:number-1,member_path:'table.csv',source_row:number,
  filename:'合成.csv',trade_time:'2026-03-02 10:00:00',amount:'50.00',currency:'CNY',summary:'转账',note:'原表没有可认定收付方向的依据',direction:null,party:{account:'6222000000000026',name:'合成乙'},cells:[{heading:'交易金额',raw:'50.00'},{heading:'摘要',raw:'转账'}]}))});
function client(more:Partial<FundsCaseClientV1>):FundsCaseClientV1 {
  return {binding:{caseId:'1',scopeKey:'directions',generation:1},stats:vi.fn(),flows:vi.fn(),preview:vi.fn(),repreview:vi.fn(),commit:vi.fn(),imports:vi.fn(),sources:vi.fn(),cleanup:vi.fn(),
    job:vi.fn().mockResolvedValueOnce(job('importing')).mockResolvedValue(job('done')),answerRowDirections:vi.fn(async()=>({case_id:'1',import_id:NEXT,started:true})),...more};
}
const open={direction:null,answered:false};
const signal=()=>new AbortController().signal;

it('takes a direction only on the rows of the review table whose original leaves it open',async()=>{
  const rows=[record(2,'imported'),record(3,'unresolved',open),
    record(4,'imported',{direction:'out',answered:true}),
    record(5,'unresolved'),{...record(6,'imported',{direction:'in',answered:false}),details:{sign_convention:'第 6 行等于第 2、3 行付款的合计'}}];
  const own=client({importReview:vi.fn(async(source:string)=>review(source,rows))}),replaced=vi.fn();
  render(<ImportReview client={own} scopeSignal={signal()} sourceId="SYN-SOURCE" memberPath="table.csv" onReplaced={replaced}/>);
  const waiting=await screen.findByRole('combobox',{name:'原始第 3 行收付方向'}) as HTMLSelectElement;
  expect(screen.getAllByRole('combobox')).toHaveLength(3);
  expect([waiting.value,(screen.getByRole('combobox',{name:'原始第 4 行收付方向'}) as HTMLSelectElement).value]).toEqual(['','out']);
  // A direction read from the whole column can be turned for the row, not taken back.
  expect([...(screen.getByRole('combobox',{name:'原始第 6 行收付方向'}) as HTMLSelectElement).options].map(item=>item.value)).toEqual(['in','out']);
  // It says what the direction rests on.
  expect(screen.getByTitle('第 6 行等于第 2、3 行付款的合计')).toBe(screen.getByRole('combobox',{name:'原始第 6 行收付方向'}));
  fireEvent.change(waiting,{target:{value:'in'}});
  expect(waiting.disabled).toBe(true);
  await waitFor(()=>expect(replaced).toHaveBeenCalledWith(expect.objectContaining({import_id:NEXT,stage:'done'})));
  expect(own.answerRowDirections).toHaveBeenCalledExactlyOnceWith('SYN-SOURCE',{rows:[{member_path:'table.csv',source_row:3,direction:'in'}]},expect.any(AbortSignal));
});

it('keeps what the original shows beside the direction the user gave',async()=>{
  const proof='余额变动与原表写明的收付相反；由用户指定为收入';
  const rows=[{...record(3,'imported',{direction:'in',answered:true}),details:{sign_convention:proof}}];
  render(<ImportReview client={client({importReview:vi.fn(async(source:string)=>review(source,rows))})} scopeSignal={signal()} sourceId="SYN-SOURCE" memberPath="table.csv" onReplaced={vi.fn()}/>);
  const answered=await screen.findByRole('combobox',{name:'原始第 3 行收付方向'}) as HTMLSelectElement;
  expect(screen.getByTitle(proof)).toBe(answered);
  // The answer can still be taken back.
  expect([answered.value,[...answered.options].map(item=>item.value)]).toEqual(['in',['','in','out']]);
});

it('offers no direction in a review nobody can write to',async()=>{
  render(<ImportReview client={client({answerRowDirections:undefined,importReview:vi.fn(async(source:string)=>review(source,[record(3,'unresolved',open)]))})}
    scopeSignal={signal()} sourceId="SYN-SOURCE" memberPath="table.csv" onReplaced={vi.fn()}/>);
  await screen.findByText('50.00');
  expect(screen.queryByRole('combobox')).toBeNull();
});

it('settles the rows of the case one by one, the next one in the import that replaced the first',async()=>{
  const own=client({rowDirections:vi.fn(async()=>listed())}),settled=vi.fn();
  render(<RowDirectionsDialog client={own} scopeSignal={signal()} onSettled={settled} onClose={vi.fn()}/>);
  fireEvent.change(await screen.findByRole('combobox',{name:'合成.csv原始第 3 行收付方向',hidden:true}),{target:{value:'out'}});
  expect(screen.getByText('正在重新核对本文件…')).toBeTruthy();
  await waitFor(()=>expect(settled).toHaveBeenCalledTimes(1));
  await waitFor(()=>expect(screen.queryByText('正在重新核对本文件…')).toBeNull());
  const second=screen.getByRole('combobox',{name:'合成.csv原始第 4 行收付方向',hidden:true}) as HTMLSelectElement;
  await waitFor(()=>expect(second.disabled).toBe(false));
  expect((screen.getByRole('combobox',{name:'合成.csv原始第 3 行收付方向',hidden:true}) as HTMLSelectElement).value).toBe('out');
  fireEvent.change(second,{target:{value:'in'}});
  await waitFor(()=>expect(settled).toHaveBeenCalledTimes(2));
  expect(vi.mocked(own.answerRowDirections!).mock.calls.map(call=>call[0])).toEqual(['a'.repeat(32),NEXT]);
});

it('says why a direction was refused and reads the rows again',async()=>{
  const own=client({rowDirections:vi.fn(async()=>listed()),job:vi.fn(async()=>job('error','按所选方向仍不能入账，原记录未改动'))}),settled=vi.fn();
  render(<RowDirectionsDialog client={own} scopeSignal={signal()} onSettled={settled} onClose={vi.fn()}/>);
  fireEvent.change(await screen.findByRole('combobox',{name:'合成.csv原始第 3 行收付方向',hidden:true}),{target:{value:'out'}});
  await screen.findByText('按所选方向仍不能入账，原记录未改动');
  await waitFor(()=>expect(own.rowDirections).toHaveBeenCalledTimes(2));
  expect((screen.getByRole('combobox',{name:'合成.csv原始第 3 行收付方向',hidden:true}) as HTMLSelectElement).value).toBe('');
  expect(settled).not.toHaveBeenCalled();
});

it('goes on with the rows that moved up when some of a page were answered, and keeps the focus on the control used',async()=>{
  const own=client({rowDirections:vi.fn(async(page=1)=>({...listed(),page,total:60}))});
  render(<RowDirectionsDialog client={own} scopeSignal={signal()} onSettled={vi.fn()} onClose={vi.fn()}/>);
  const used=await screen.findByRole('combobox',{name:'合成.csv原始第 3 行收付方向'}) as HTMLSelectElement;
  used.focus();
  fireEvent.change(used,{target:{value:'in'}});
  await waitFor(()=>expect(used.disabled).toBe(false));
  expect(document.activeElement).toBe(used);
  fireEvent.click(screen.getByRole('button',{name:'下一页'}));
  await waitFor(()=>expect(own.rowDirections).toHaveBeenLastCalledWith(1,expect.any(AbortSignal)));
  expect(own.rowDirections).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole('button',{name:'下一页'}));
  await waitFor(()=>expect(own.rowDirections).toHaveBeenLastCalledWith(2,expect.any(AbortSignal)));
});

it('takes whose account stands above a table on the row that asks, and takes the answer back',async()=>{
  const own=[{column:1,header:'交易金额',value:'50.00',fields:['amount']},{column:2,header:'账号',value:'SYN-ABOVE',fields:['self_account']}];
  const rows=[{...record(3,'imported'),original:own,table_account:{value:null}},record(4,'imported')];
  const answered=[{...record(3,'unresolved'),table_account:{value:'dealings' as const}},record(4,'unresolved')];
  const answerImport=vi.fn(async()=>({case_id:'1',import_id:NEXT,started:true})),replaced=vi.fn();
  const shown=render(<ImportReview client={client({answerImport,importReview:vi.fn(async(source:string)=>review(source,rows))})} scopeSignal={signal()} sourceId="SYN-SOURCE" memberPath="table.csv" onReplaced={replaced}/>);
  const asks=await screen.findByRole('combobox',{name:'原始第 3 行表上方的账号'}) as HTMLSelectElement;
  expect([screen.getAllByRole('combobox').length,asks.value,[...asks.options].map(item=>item.value)]).toEqual([1,'',['','statement','dealings']]);
  // The number it is about stands with it, beside the direction.
  expect(asks.closest('td')?.textContent).toContain('SYN-ABOVE');
  const heads=screen.getAllByRole('columnheader').map(head=>head.textContent);
  expect(heads.findIndex(text=>text?.includes('本方账号'))-heads.findIndex(text=>text?.includes('交易方向'))).toBe(1);
  fireEvent.change(asks,{target:{value:'dealings'}});
  await waitFor(()=>expect(replaced).toHaveBeenCalledWith(expect.objectContaining({import_id:NEXT,stage:'done'})));
  expect(answerImport).toHaveBeenLastCalledWith('SYN-SOURCE',{answers:[{member_path:'table.csv',source_row:3,field:'account',value:'dealings'}]},expect.any(AbortSignal));
  shown.unmount();
  // Where no row of the table counts any more, the column that takes the answer back still stands.
  render(<ImportReview client={client({answerImport,importReview:vi.fn(async(source:string)=>({...review(source,answered),counts:{all:2,review:2,accepted:0}}))})} scopeSignal={signal()} sourceId="SYN-SOURCE" memberPath="table.csv" onReplaced={replaced}/>);
  const given=await screen.findByRole('combobox',{name:'原始第 3 行表上方的账号'}) as HTMLSelectElement;
  expect(given.value).toBe('dealings');
  fireEvent.change(given,{target:{value:''}});
  await waitFor(()=>expect(answerImport).toHaveBeenLastCalledWith('SYN-SOURCE',{answers:[{member_path:'table.csv',source_row:3,field:'account',value:null}]},expect.any(AbortSignal)));
});

it('says the same for every account of the table that asks, and takes all of them back at once',async()=>{
  const answerImport=vi.fn(async()=>({case_id:'1',import_id:NEXT,started:true})),replaced=vi.fn();
  const own=client({answerImport,importReview:vi.fn(async(source:string)=>review(source,[record(3,'imported',{...open,accounts:3}),record(4,'imported',{direction:'in',answered:true,accounts:12}),record(5,'imported',open)]))});
  render(<ImportReview client={own} scopeSignal={signal()} sourceId="SYN-SOURCE" memberPath="table.csv" onReplaced={replaced}/>);
  const asks=await screen.findByRole('combobox',{name:'原始第 3 行收付方向'}) as HTMLSelectElement;
  const values=(row:number)=>[...(screen.getByRole('combobox',{name:`原始第 ${row} 行收付方向`}) as HTMLSelectElement).options].map(item=>item.value);
  expect([values(3),values(4),values(5)]).toEqual([['','in','out','all:in','all:out'],['','in','out','all:','all:out'],['','in','out']]);
  expect([...document.querySelectorAll('optgroup')].map(group=>group.label)).toEqual(['本表 3 个账号相同','本表 12 个账号相同']);
  fireEvent.change(asks,{target:{value:'all:in'}});
  await waitFor(()=>expect(answerImport).toHaveBeenLastCalledWith('SYN-SOURCE',{answers:[{member_path:'table.csv',source_row:3,field:'direction',value:'in'}],accounts:3},expect.any(AbortSignal)));
  await waitFor(()=>expect(replaced).toHaveBeenCalledOnce());
  await waitFor(()=>expect(asks.disabled).toBe(false));
  fireEvent.change(screen.getByRole('combobox',{name:'原始第 4 行收付方向'}),{target:{value:'all:'}});
  await waitFor(()=>expect(answerImport).toHaveBeenLastCalledWith('SYN-SOURCE',{answers:[{member_path:'table.csv',source_row:4,field:'direction',value:null}],accounts:12},expect.any(AbortSignal)));
  expect(own.answerRowDirections).not.toHaveBeenCalled();
});

it('takes whether a row counts, and shows what the original says against the answer',async()=>{
  const rows=[{...record(3,'imported'),row_status:{value:null,candidates:['counted' as const,'not_counted' as const],reason:'交易状态认不出'}},record(4,'imported'),
    {...record(5,'non_transaction'),row_status:{value:'not_counted' as const,candidates:['counted' as const,'not_counted' as const],against:'原件现在照常计入'}},
    {...record(7,'non_transaction'),original:null}];
  const answerImport=vi.fn(async()=>({case_id:'1',import_id:NEXT,started:true})),replaced=vi.fn();
  render(<ImportReview client={client({answerImport,importReview:vi.fn(async(source:string)=>review(source,rows))})} scopeSignal={signal()} sourceId="SYN-SOURCE" memberPath="table.csv" onReplaced={replaced}/>);
  const asks=await screen.findByRole('combobox',{name:'原始第 3 行是否计入'}) as HTMLSelectElement;
  expect(screen.getAllByRole('combobox')).toHaveLength(2);
  expect(screen.getByTitle('交易状态认不出')).toBe(asks);
  expect([...asks.options].map(item=>item.text)).toEqual(['待定','计入','不计入']);
  expect(screen.getByText('原件现在照常计入').closest('tr')?.getAttribute('data-record')).toBe('4');
  expect(screen.getAllByText('原始单元格不可用')).toHaveLength(1);
  fireEvent.change(screen.getByRole('combobox',{name:'原始第 5 行是否计入'}),{target:{value:''}});
  await waitFor(()=>expect(replaced).toHaveBeenCalledTimes(1));
  expect(answerImport).toHaveBeenLastCalledWith('SYN-SOURCE',{answers:[{member_path:'table.csv',source_row:5,field:'status',value:null}]},expect.any(AbortSignal));
});

it('asks of a listed row whether it counts, and says how a counted one stands, with whom and for how many rows',async()=>{
  const page=listed(),answerImport=vi.fn(async()=>({case_id:'1',import_id:NEXT,started:true}));
  const own=client({answerImport:answerImport as never,rowDirections:vi.fn(async()=>({...page,items:[{...page.items[0],row_status:{value:null,candidates:['counted' as const,'not_counted' as const]}},
    {...page.items[1],counted_as:'in' as const,covers:2}]}))}),settled=vi.fn();
  render(<RowDirectionsDialog client={own} scopeSignal={signal()} onSettled={settled} onClose={vi.fn()}/>);
  const counts=await screen.findByRole('combobox',{name:'合成.csv原始第 3 行是否计入',hidden:true}) as HTMLSelectElement;
  expect(screen.queryByRole('combobox',{name:'合成.csv原始第 3 行收付方向',hidden:true})).toBeNull();
  const row=screen.getByRole('combobox',{name:'合成.csv原始第 4 行收付方向',hidden:true}).closest('tr')!.textContent!;
  for(const said of ['合成乙','6222000000000026','交易金额「50.00」','同表另有 2 行 CNY 记录随本行认定','暂按收入计入'])expect(row).toContain(said);
  fireEvent.change(counts,{target:{value:'not_counted'}});
  await waitFor(()=>expect(settled).toHaveBeenCalledTimes(1));
  expect(answerImport).toHaveBeenCalledWith('a'.repeat(32),{answers:[{member_path:'table.csv',source_row:3,field:'status',value:'not_counted'}]},expect.anything());
  await waitFor(()=>expect(counts.value).toBe('not_counted'));
  expect(own.answerRowDirections).not.toHaveBeenCalled();
});

it('takes the amount the balances prove as it stands, or one the user writes, and gives it back',async()=>{
  const page=listed(),[first,second]=page.items;
  const items=[{...first,amount:null,row_amount:{value:null,ways:['stated' as const],proved:'25000.50'}},
    {...second,amount:null,row_amount:{value:null,ways:['in' as const,'out' as const],proved:null}}];
  const written:unknown[]=[],own=client({rowDirections:vi.fn(async()=>({...page,items})),job:vi.fn().mockResolvedValue(job('done')),
    answerImport:vi.fn(async(_source,body)=>{written.push(body.answers[0].value);return {case_id:'1',import_id:NEXT,started:true};})});
  render(<RowDirectionsDialog client={own} scopeSignal={signal()} onSettled={vi.fn()} onClose={vi.fn()}/>);
  const proved=await screen.findByRole('form',{name:'合成.csv原始第 3 行交易金额'}),written2=screen.getByRole('form',{name:'合成.csv原始第 4 行交易金额'});
  expect((within(proved).getByRole('textbox') as HTMLInputElement).value).toBe('25000.50');
  expect(within(proved).queryByRole('combobox')).toBeNull();
  // Nothing proves the other: neither an empty field nor a figure without its way is taken.
  const take=()=>within(written2).getByRole('button',{name:'计入'}) as HTMLButtonElement;
  expect(take().disabled).toBe(true);
  fireEvent.change(within(written2).getByRole('textbox'),{target:{value:'1,300.5'}});
  expect(take().disabled).toBe(true);
  fireEvent.change(within(written2).getByRole('combobox'),{target:{value:'out'}});
  fireEvent.click(take());
  await waitFor(()=>expect(written).toEqual(['out:1300.5']));
  fireEvent.click(await within(screen.getByRole('form',{name:'合成.csv原始第 3 行交易金额'})).findByRole('button',{name:'计入'}));
  await waitFor(()=>expect(written).toEqual(['out:1300.5','25000.50']));
  fireEvent.click(await within(screen.getByRole('form',{name:'合成.csv原始第 3 行交易金额'})).findByRole('button',{name:'撤回'}));
  await waitFor(()=>expect(written).toEqual(['out:1300.5','25000.50',null]));
});
