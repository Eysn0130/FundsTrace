import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import {expect,it,vi} from 'vitest';
import type {CurrencyQuestionList} from '../../../contracts/api-v1';
import type {FundsCaseClientV1} from '../panel/host';
import {CurrencyQuestionsDialog} from './CurrencyQuestions';

const SOURCE='a'.repeat(32);
const listed=():CurrencyQuestionList=>({case_id:'1',currencies:['HKD','USD'],items:[
  {source_id:SOURCE,member_path:'合成.csv',source_row:4,filename:'合成.csv',account:'62000001',rows:1200,proven:'USD',value:null},
  {source_id:'b'.repeat(32),member_path:'table.csv',source_row:2,filename:'另一份.zip',account:'62000002',rows:3,proven:'',value:'EUR'}]});
const client=(more:Partial<FundsCaseClientV1>={})=>({binding:{caseId:'1',scopeKey:'currencies',generation:1},currencyQuestions:vi.fn(async()=>listed()),
  answerImport:vi.fn(async()=>({case_id:'1',import_id:SOURCE,started:false})),...more}) as unknown as FundsCaseClientV1;
const open=(own:FundsCaseClientV1,settled=vi.fn())=>{
  render(<CurrencyQuestionsDialog client={own} scopeSignal={new AbortController().signal} onSettled={settled} onClose={vi.fn()}/>);
  return settled;
};
const choice=(name:string)=>screen.findByRole('combobox',{name}) as Promise<HTMLSelectElement>;

it('takes one currency for the rows of a file, or as they are counted, and takes it back',async()=>{
  const own=client(),settled=open(own),used=await choice('合成.csv 62000001币种');
  expect(screen.getByText('原件未写币种，其他行已证明是 USD')).toBeTruthy();
  expect(screen.getByText('1,200 条')).toBeTruthy();
  expect([...used.options].map(item=>item.value)).toEqual(['','HKD','USD','as_counted']);
  used.focus();
  for (const [index,value] of ['USD','as_counted',''].entries()) {
    fireEvent.change(used,{target:{value}});
    expect([used.disabled,used.value]).toEqual([true,value]);
    await waitFor(()=>expect(settled).toHaveBeenCalledTimes(index+1));
    await waitFor(()=>expect(used.disabled).toBe(false));
    expect([used.value,document.activeElement===used]).toEqual([value,true]);
    expect(own.answerImport).toHaveBeenLastCalledWith(SOURCE,{answers:[{member_path:'合成.csv',source_row:4,field:'currency',value:value||null}]},expect.any(AbortSignal));
  }
  // An answer the case no longer lists as a currency stays to be read.
  expect((await choice('另一份.zip · table.csv 62000002币种')).value).toBe('EUR');
});

it('says why an answer was refused and reads the files again',async()=>{
  const own=client({answerImport:vi.fn(async()=>{throw new Error('该行没有这一待定项');})}),settled=open(own),used=await choice('合成.csv 62000001币种');
  fireEvent.change(used,{target:{value:'USD'}});
  await screen.findByText('该行没有这一待定项');
  await waitFor(()=>expect(own.currencyQuestions).toHaveBeenCalledTimes(2));
  expect(used.value).toBe('');
  expect(settled).not.toHaveBeenCalled();
});

it('offers no choice where nobody can write',async()=>{
  open(client({answerImport:undefined}));
  expect((await choice('合成.csv 62000001币种')).disabled).toBe(true);
});
