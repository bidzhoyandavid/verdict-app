import type { TFunction } from 'i18next'

import type { DevTask } from '@/api/tests'
import { formatDay } from '@/lib/days'

/** Разделы задачи, которые пишут люди и ассистент (S16). */
export const SECTIONS = ['summary', 'logging', 'acceptance'] as const

function percent(share: number, locale: string): string {
  return share.toLocaleString(locale, { style: 'percent', maximumFractionDigits: 1 })
}

/** Параметры эксперимента подписями: одни и те же на экране и в скопированном тексте. */
export function parameterRows(task: DevTask, t: TFunction, locale: string): [string, string][] {
  const found = task.parameters
  if (!found) return []
  const rows: [string, string][] = [
    [t('tests.plan.fields.platform'), t(`tests.platforms.${found.platform}`)],
    [t('tests.plan.fields.variants'), String(found.variants)],
    [
      t('tests.plan.fields.shares'),
      found.shares.map((share) => percent(share, locale)).join(' / '),
    ],
    [
      t('tests.plan.fields.randomization_unit'),
      found.randomization_unit ? t(`tests.plan.units.${found.randomization_unit}`) : '',
    ],
    [t('tests.plan.fields.audience'), found.audience],
    [t('tests.plan.fields.exclusions'), found.exclusions],
    [t('tests.task.duration'), found.duration_days === null ? '' : String(found.duration_days)],
    [
      t('tests.plan.fields.planned_start'),
      found.planned_start ? formatDay(found.planned_start, locale) : '',
    ],
    [t('tests.task.planVersion'), String(found.plan_version)],
  ]
  return rows.filter(([, value]) => value !== '')
}

/** Текст для «Скопировать»: Markdown, его понимают и Jira, и Kaiten, и Linear. */
export function devTaskText(name: string, task: DevTask, t: TFunction, locale: string): string {
  const rows = parameterRows(task, t, locale)
  if (task.flag_key) rows.unshift([t('tests.task.fields.flag_key'), `\`${task.flag_key}\``])
  const section = (title: string, text: string) => `## ${title}\n\n${text}`
  return [
    `# ${name}`,
    ...(task.summary ? [section(t('tests.task.fields.summary'), task.summary)] : []),
    section(
      t('tests.task.parameters'),
      rows.map(([label, value]) => `- ${label}: ${value}`).join('\n'),
    ),
    ...(['logging', 'acceptance'] as const)
      .filter((field) => task[field])
      .map((field) => section(t(`tests.task.fields.${field}`), task[field])),
  ].join('\n\n')
}
