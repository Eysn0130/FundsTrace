import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import {expect,it,vi} from 'vitest';
import type {TableQuestionList} from '../../../contracts/api-v1';
import type {FundsCaseClientV1} from '../panel/host';
import {TableQuestionsDialog} from './TableQuestions';

const [ONE,NEXT]=['a'.repeat(32),'b'.repeat(32)];
const listed=(source=ONE,value:string|null=null,answerable=true):TableQuestionList=>({case_id:'1',items:[{source_id:source,filename:'流水.xlsx',member_path:'worksheets/0002',sheet:'乙',
  source_row:2,field:'unit',reason:'本表没有写金额单位，已按元计入，请核对',cells:[{heading:'交易金额',raw:'12.50'}],candidates:['元','万元'],value,answerable,count:30,
  rows:[{source_row:2,trade_time:'2026-05-01 08:01:02',amount:value==='万元'?'125000.00':'12.50',currency:'CNY'}]}]});
const show=(own:Partial<FundsCaseClientV1>,settled=vi.fn())=>{
  const client={binding:{caseId:'1',scopeKey:'tables',generation:1},answerImport:vi.fn(async()=>({case_id:'1',import_id:NEXT,started:true})),
    job:vi.fn(async()=>({case_id:'1',import_id:NEXT,stage:'done'})),...own} as unknown as FundsCaseClientV1;
  render(<TableQuestionsDialog client={client} scopeSignal={new AbortController().signal} onSettled={settled} onClose={vi.fn()}/>);
  return {client,settled};
};
const choice=()=>screen.findByRole('combobox',{name:'流水.xlsx工作表「乙」金额单位'}) as Promise<HTMLSelectElement>;

it('answers once for the whole table and waits until the original is read again',async()=>{
  const tableQuestions=vi.fn().mockResolvedValueOnce(listed()).mockResolvedValue(listed(NEXT,'万元')),{client,settled}=show({tableQuestions}),used=await choice();
  expect(screen.getByText('共 30 行')).toBeTruthy();
  expect(screen.getByText('交易金额「12.50」')).toBeTruthy();
  fireEvent.change(used,{target:{value:'万元'}});
  expect([used.disabled,used.value]).toEqual([true,'万元']);
  await waitFor(()=>expect(settled).toHaveBeenCalledTimes(1));
  expect(client.answerImport).toHaveBeenCalledWith(ONE,{answers:[{member_path:'worksheets/0002',source_row:2,field:'unit',value:'万元'}]},expect.any(AbortSignal));
  expect(client.job).toHaveBeenCalledWith(NEXT,expect.any(AbortSignal));
  await screen.findByText(/125,000\.00/);
  expect((await choice()).value).toBe('万元');
});

it('says why the new reading failed and keeps what was',async()=>{
  const {settled}=show({tableQuestions:vi.fn(async()=>listed()),job:vi.fn(async()=>({case_id:'1',import_id:NEXT,stage:'error',error:'所选表区与原件不符'})) as never}),used=await choice();
  fireEvent.change(used,{target:{value:'万元'}});
  await screen.findByText('所选表区与原件不符');
  await waitFor(()=>expect([used.value,used.disabled]).toEqual(['',false]));
  expect(settled).not.toHaveBeenCalled();
});

it('offers no choice where the original is gone',async()=>{
  show({tableQuestions:vi.fn(async()=>listed(ONE,null,false))});
  expect((await choice()).disabled).toBe(true);
});

it('names the columns to choose from and the answers that are no word of the original',async()=>{
  const [item]=listed().items,items=[
    {...item,field:'party' as const,source_row:3,candidates:['column_5','column_6','as_counted']},
    {...item,field:'written_currency' as const,source_row:4,candidates:['CNY','USD','as_written']}];
  show({tableQuestions:vi.fn(async()=>({case_id:'1',items}))});
  const texts=(name:string)=>screen.findByRole('combobox',{name:`流水.xlsx工作表「乙」${name}`}).then(found=>[...(found as HTMLSelectElement).options].map(option=>option.text));
  expect(await texts('对方账号')).toEqual(['待定','以第 5 列为准','以第 6 列为准','照现在计']);
  expect(await texts('币种')).toEqual(['待定','CNY','USD','照原文另计']);
});
