import {fireEvent,render,screen,waitFor,within} from '@testing-library/react';
import {expect,it,vi} from 'vitest';
import type {DateQuestionList} from '../../../contracts/api-v1';
import type {FundsCaseClientV1} from '../panel/host';
import {DateQuestionsDialog} from './DateQuestions';

const [EARLY,LATE]=['2024-03-22','2024-03-23'],[ONE,TWO]=['a'.repeat(32),'b'.repeat(32)];
const listed=(value:string|null=null,answerable=true):DateQuestionList=>({case_id:'1',items:[{source_id:ONE,member_path:'甲.csv',source_row:4,account:'62000001',amount:'44.40',
  currency:'CNY',clock:'23:59:59',counted_as:value??EARLY,value,days:[{day:EARLY,filename:'甲.csv',source_id:ONE,member_path:'甲.csv',source_row:4,answerable:true},
    {day:LATE,filename:'乙.zip',source_id:TWO,member_path:'table.csv',source_row:9,answerable}]}]});
const show=(own:Partial<FundsCaseClientV1>,settled=vi.fn())=>{
  const client={binding:{caseId:'1',scopeKey:'dates',generation:1},answerImport:vi.fn(async()=>({case_id:'1',import_id:ONE,started:false})),...own} as unknown as FundsCaseClientV1;
  render(<DateQuestionsDialog client={client} scopeSignal={new AbortController().signal} onSettled={settled} onClose={vi.fn()}/>);
  return {client,settled};
};
const choice=(day=EARLY)=>screen.findByRole('combobox',{name:`62000001 ${day} 23:59:59交易日期`}) as Promise<HTMLSelectElement>;

it('shows both original rows, writes the day chosen and reads the list again',async()=>{
  const dateQuestions=vi.fn().mockResolvedValueOnce(listed()).mockResolvedValueOnce(listed(LATE)).mockResolvedValue(listed());
  const {client,settled}=show({dateQuestions}),used=await choice();
  expect(screen.getByText(`暂按 ${EARLY} 计入`)).toBeTruthy();
  const row=used.closest('tr')!;
  expect(within(row).getByText('甲.csv · 原始第 4 行',{exact:false})).toBeTruthy();
  expect(within(row).getByText('乙.zip · table.csv · 原始第 9 行',{exact:false})).toBeTruthy();
  used.focus(); fireEvent.change(used,{target:{value:LATE}});
  expect([used.disabled,used.value]).toEqual([true,LATE]);
  await waitFor(()=>expect(settled).toHaveBeenCalledTimes(1));
  const after=await choice(LATE);
  await waitFor(()=>expect([after.disabled,after.value,document.activeElement===after]).toEqual([false,LATE,true]));
  expect(screen.queryByText(/^暂按/)).toBeNull();
  expect(client.answerImport).toHaveBeenLastCalledWith(ONE,{answers:[{member_path:'甲.csv',source_row:4,field:'date',value:LATE}]},expect.any(AbortSignal));
  fireEvent.change(after,{target:{value:''}});
  await choice(EARLY);
  expect(client.answerImport).toHaveBeenLastCalledWith(ONE,{answers:[{member_path:'甲.csv',source_row:4,field:'date',value:null}]},expect.any(AbortSignal));
});

it('says why an answer was refused and reads the list again',async()=>{
  const dateQuestions=vi.fn(async()=>listed()),{settled}=show({dateQuestions,answerImport:vi.fn(async()=>{throw new Error('所选原行没有这一问题');})}),used=await choice();
  fireEvent.change(used,{target:{value:LATE}});
  await screen.findByText('所选原行没有这一问题');
  await waitFor(()=>expect(dateQuestions).toHaveBeenCalledTimes(2));
  await waitFor(()=>expect([used.value,used.disabled]).toEqual(['',false]));
  expect(settled).not.toHaveBeenCalled();
});

it('offers no day whose original is gone, and no choice where nobody can write',async()=>{
  show({dateQuestions:vi.fn(async()=>listed(null,false)),answerImport:undefined});
  const used=await choice();
  expect(used.disabled).toBe(true);
  expect([...used.options].map(option=>option.disabled)).toEqual([false,false,true]);
});
