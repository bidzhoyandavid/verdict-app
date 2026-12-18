import {
  BookText,
  Building2,
  Database,
  FlaskConical,
  History,
  type LucideIcon,
  Ruler,
  Users,
} from 'lucide-react'

export interface Section {
  path: string
  /** Ключ в i18n: nav.<titleKey>. */
  titleKey: string
  icon: LucideIcon
  /** Этап ТЗ (раздел 17), на котором появляется экран. */
  stage: number
}

// Основная навигация — screens-spec 0.1. Тесты (S6) — стартовый экран.
export const MAIN_SECTIONS: Section[] = [
  { path: '/tests', titleKey: 'tests', icon: FlaskConical, stage: 4 },
  { path: '/history', titleKey: 'history', icon: History, stage: 9 },
]

export const SETTINGS_SECTIONS: Section[] = [
  { path: '/settings/context', titleKey: 'context', icon: Building2, stage: 1 },
  { path: '/settings/members', titleKey: 'members', icon: Users, stage: 1 },
  { path: '/settings/connections', titleKey: 'connections', icon: Database, stage: 2 },
  { path: '/settings/metrics', titleKey: 'metrics', icon: Ruler, stage: 3 },
  { path: '/settings/queries', titleKey: 'queries', icon: BookText, stage: 3 },
]

export const ALL_SECTIONS = [...MAIN_SECTIONS, ...SETTINGS_SECTIONS]

/** Разделы с настоящим экраном: у остальных пока заглушка с номером этапа. */
export const REAL_STAGE_3 = new Set(['/settings/metrics', '/settings/queries', '/tests'])

export const HOME_PATH = '/tests'
