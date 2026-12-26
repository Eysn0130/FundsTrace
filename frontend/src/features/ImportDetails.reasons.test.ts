import { expect, it } from 'vitest';
import { feedbackReason, mappingExplanation } from './ImportDetails';

it('names the record reasons of the ordinary structure reading', () => {
  expect(feedbackReason('footer_note')).toContain('表尾');
  expect(feedbackReason('total_line')).toContain('合计行，未计入');
  expect(feedbackReason('summary_row')).toContain('汇总行，未计入');
  expect(feedbackReason('overlap_number_unknown')).toContain('缺少编号证据');
  expect(feedbackReason('direction_answered_elsewhere')).toContain('相反的收付方向');
  expect(feedbackReason('direction_balanced_elsewhere')).toContain('相反');
  expect(feedbackReason('registered_original_unreadable')).toContain('回读失败');
  expect(feedbackReason('repeat_check_unavailable')).toContain('尚不能核对是否重复');
  expect(feedbackReason('row_group_part')).toContain('合读为一笔');
  expect(feedbackReason('header_upper_row')).toContain('两行表头');
});

it('explains the mapping bases of the ordinary structure reading', () => {
  const explained = (basis: string) => mappingExplanation({ member_path: 'statement.csv', field: 'trade_time', column: '记账日期', basis });
  expect(explained('reading_header_alias')).toContain('按常见表头写法识别');
  expect(explained('paired_split_heading')).toContain('成对识别');
  expect(explained('query_condition_owner')).toContain('查询条件');
  expect(explained('own_account_in_name')).toContain('文件名');
  expect(explained('own_account_above_header')).toContain('表头上方');
});
