import { useTranslation } from './I18nContext';

const en = {
  title: 'Online evaluation', workflow: 'Workflow', revisions: 'Revisions to evaluate',
  revision: 'Revision', sampleSize: 'Runs to score per revision', evaluate: 'Evaluate sample', rubric: 'Rubric',
  judge: 'Judge model', score: 'Mean score out of 100', scored: 'Scored', failed: 'Failed', running: 'Running',
  groupHelp: 'Compare revisions that share the same rubric and judge model.',
  empty: 'No scores yet. Configure settings.online_evaluation and finish a production run of that revision.',
  error: 'Could not load workflow evaluations.', failedSample: 'Could not complete the evaluation request.',
  enableRubric: 'Enable an evaluation rubric', outputSteps: 'Output steps shared with the judge',
  criterion: 'Criterion ID', instructions: 'Scoring instructions', weight: 'Weight',
  addCriterion: 'Add criterion', removeCriterion: 'Remove criterion',
  invalidRubric: 'Choose output steps and complete each criterion with a unique ID and weight.',
  dataScope: 'Only the selected completed outputs are sent to the organization’s configured judge.',
  automaticSample: 'Automatic sample (%)',
  automaticSampleHelp: '0 keeps evaluation on demand. Higher values allow background scoring within the department budget.',
  result: (scored: number, existing: number, failed: number, missing: number) =>
    `Scored ${scored}, already recorded ${existing}, failed ${failed}, ineligible ${missing}.`,
};
const he: typeof en = {
  title: 'הערכת ריצות', workflow: 'תהליך עבודה', revisions: 'גרסאות להערכה',
  revision: 'גרסה', sampleSize: 'ריצות לדירוג בכל גרסה', evaluate: 'הערכת מדגם', rubric: 'כללי הערכה',
  judge: 'מודל הערכה', score: 'ממוצע מתוך 100', scored: 'דורגו', failed: 'נכשלו', running: 'בהערכה',
  groupHelp: 'אפשר להשוות ציונים בין גרסאות שחולקות את אותם כללים ומודל הערכה.',
  empty: 'אין ציונים עדיין. יש להגדיר settings.online_evaluation ולהשלים ריצת ייצור של הגרסה.',
  error: 'לא ניתן לטעון הערכות.', failedSample: 'לא ניתן להשלים את בקשת ההערכה.',
  enableRubric: 'הפעלת כללי הערכה', outputSteps: 'שלבים שהפלט שלהם יישלח למודל',
  criterion: 'מזהה קריטריון', instructions: 'הוראות לדירוג', weight: 'משקל',
  addCriterion: 'הוספת קריטריון', removeCriterion: 'הסרת קריטריון',
  invalidRubric: 'יש לבחור שלבי פלט ולהשלים מזהה ייחודי ומשקל לכל קריטריון.',
  dataScope: 'רק הפלטים הנבחרים של שלבים שהושלמו נשלחים למודל שהוגדר בארגון.',
  automaticSample: 'אחוז ריצות לדגימה אוטומטית',
  automaticSampleHelp: '0 משאיר הערכה לפי בקשה. ערך גבוה יותר מאפשר הערכה ברקע במסגרת תקציב המחלקה.',
  result: (scored: number, existing: number, failed: number, missing: number) =>
    `דורגו ${scored}, כבר תועדו ${existing}, נכשלו ${failed}, לא היו כשירות ${missing}.`,
};

export function useWorkflowEvaluationText() {
  return useTranslation().locale === 'he' ? he : en;
}
