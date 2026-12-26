import { useTranslation } from './I18nContext';

const en = {
  impact: 'PR impact', workflow: 'Workflow', tracked: 'Tracked PRs', merged: 'Merged', reverted: 'Verified reverts',
  open: 'Open', closed: 'Closed without merge', unobserved: 'Status unobserved',
  comments: 'Review comments observed', mergeTime: 'Avg. hours to merge',
  window: 'Publication window', day: '24 hours', week: '7 days', month: '30 days',
  empty: 'No tracked pull requests in this period.',
  error: 'Could not load pull request impact.', refresh: 'Refresh',
  reconcile: 'Refresh PR impact', candidate: 'Revert commit SHA (optional)', cancel: 'Cancel',
  discover: 'Search the target branch for a revert', revertScanPartial: 'The revert search covered only part of the branch history.',
  candidateInvalid: 'Enter a full 40-character Git commit SHA.',
  reconciled: 'PR impact refreshed.', partial: 'The review comment scan was partial.',
  verified: 'Revert verified on the target branch.', unverified: 'The candidate was not verified as a revert.',
  reconcileFailed: 'Could not verify PR impact with the current access and evidence.',
};
const he: typeof en = {
  impact: 'השפעה על בקשות מיזוג', workflow: 'תהליך עבודה', tracked: 'בקשות במעקב', merged: 'מוזגו', reverted: 'ביטולים שאומתו',
  open: 'פתוחות', closed: 'נסגרו ללא מיזוג', unobserved: 'סטטוס שלא נקלט',
  comments: 'תגובות ביקורת שנקלטו', mergeTime: 'ממוצע שעות למיזוג',
  window: 'טווח פרסום', day: '24 שעות', week: '7 ימים', month: '30 ימים',
  empty: 'אין בקשות מיזוג במעקב בתקופה הזו.',
  error: 'לא ניתן לטעון את מדדי בקשות המיזוג.', refresh: 'רענון',
  reconcile: 'רענון מדדי PR', candidate: 'SHA של קומיט הביטול (אופציונלי)', cancel: 'ביטול',
  discover: 'חיפוש ביטול בענף היעד', revertScanPartial: 'חיפוש הביטול כיסה רק חלק מהיסטוריית הענף.',
  candidateInvalid: 'יש להזין SHA מלא בן 40 תווים.',
  reconciled: 'מדדי ה־PR עודכנו.', partial: 'סריקת תגובות הביקורת הייתה חלקית.',
  verified: 'הביטול אומת בענף היעד.', unverified: 'הקומיט לא אומת כקומיט ביטול.',
  reconcileFailed: 'לא ניתן לאמת את המדדים עם הראיות וההרשאות הנוכחיות.',
};

export function useWorkflowImpactText() {
  return useTranslation().locale === 'he' ? he : en;
}
