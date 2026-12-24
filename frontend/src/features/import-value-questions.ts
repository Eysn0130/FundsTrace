import type { RegionValue } from '../../../contracts/api-v1';

/** A unit or a day/month order the source leaves open, as `value_questions` of a document lists it. */
export type ValueQuestion = Omit<RegionValue, 'value'> & {
  columns: number[]; options: NonNullable<RegionValue['value']>[]; value: RegionValue['value'];
};
type Document = Record<string, unknown>;

const names: Record<RegionValue['reading'], string> = { unit: '单位', unit_blank: '空白格单位', balance_unit: '余额单位', day_order: '日期顺序' };
export const questionName = (question: ValueQuestion) => names[question.reading];
export const optionName = (question: ValueQuestion, value: NonNullable<RegionValue['value']>) =>
  value === 'same' ? '与金额相同' : value === 'dmy' ? '日 / 月 / 年' : value === 'mdy' ? '月 / 日 / 年' : value;

export function valueQuestions(document: Document): ValueQuestion[] {
  const listed = document.value_questions;
  if (!Array.isArray(listed)) return [];
  return listed.filter(row => row && row.reading in names && Number.isInteger(row.column) && Number.isInteger(row.header_row)
    && Array.isArray(row.columns) && Array.isArray(row.options))
    .map(({ reading, header_row, column, columns, options, value }) => ({ member_path: String(document.member_path), reading, header_row, column,
      columns, options, value: value ?? null }));
}
export const unanswered = (documents: Document[]) => documents.some(document => valueQuestions(document).some(row => row.value === null));

function headings(document: Document, header: number) {
  const later = (document.region_columns as Record<string, unknown> | undefined)?.[String(header)];
  return JSON.stringify(Array.isArray(later) ? later : document.columns);
}
/**
 * What one choice answers: the question itself and, where the source has more tables of the same headings, theirs too while
 * nobody answered them. One source writes the dates of one heading one way, so a day order always goes to all of them.
 */
export function answersFor(documents: Document[], question: ValueQuestion, value: RegionValue['value']): RegionValue[] {
  const own = documents.find(document => document.member_path === question.member_path);
  const table = own && headings(own, question.header_row);
  return documents.flatMap(document => valueQuestions(document).filter(row => {
    if (row.member_path === question.member_path && row.header_row === question.header_row
      && row.reading === question.reading && row.column === question.column) return true;
    if (row.reading !== question.reading || row.column !== question.column || headings(document, row.header_row) !== table) return false;
    return question.reading === 'day_order' ? value === null ? row.value !== null : true
      : value !== null && row.value === null && row.options.includes(value);
  }).map(({ member_path, header_row, column, reading }) => ({ member_path, header_row, column, reading, value })));
}
