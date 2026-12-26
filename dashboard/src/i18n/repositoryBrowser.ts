import { useTranslation } from './I18nContext';

const en = {
  branchError: 'Could not load branches. You can enter a branch or tag manually.',
  retryBranches: 'Retry loading branches',
  branchPartial: 'Some branches are unavailable. You can enter a branch or tag manually.',
  openDiff: 'View diff here',
  title: 'Pull request changes',
  diffError: 'The recorded diff is unavailable.',
  diffChanged: 'The pull request changed since this evidence was recorded.',
  diffPartial: 'Some file changes or patches are unavailable.',
  noPatch: 'Patch unavailable',
  noFiles: 'No file changes to display.',
};

const he: typeof en = {
  branchError: 'טעינת הענפים נכשלה. אפשר להזין ענף או תג ידנית.',
  retryBranches: 'טעינת ענפים מחדש',
  branchPartial: 'חלק מהענפים אינם מוצגים. אפשר להזין ענף או תג ידנית.',
  openDiff: 'הצגת השינויים כאן',
  title: 'שינויים ב־Pull Request',
  diffError: 'השינויים שתועדו אינם זמינים.',
  diffChanged: 'ה־Pull Request השתנה מאז תיעוד הראיות.',
  diffPartial: 'חלק מהקבצים או השינויים אינם זמינים.',
  noPatch: 'השינויים בקובץ אינם זמינים',
  noFiles: 'אין שינויים בקבצים להצגה.',
};

export function useRepositoryBrowserText() {
  return useTranslation().dir === 'rtl' ? he : en;
}
