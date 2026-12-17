import { Navigate, type RouteObject } from 'react-router'

import { AppLayout } from '@/app/layout/AppLayout'
import { ALL_SECTIONS, HOME_PATH } from '@/app/routes'
import { NotFoundPage } from '@/pages/not-found/NotFoundPage'
import { PlaceholderPage } from '@/pages/placeholder/PlaceholderPage'

// Маршруты без привязки к типу роутера: браузер в приложении, память — в тестах.
export const routes: RouteObject[] = [
  {
    element: <AppLayout />,
    children: [
      { index: true, element: <Navigate to={HOME_PATH} replace /> },
      ...ALL_SECTIONS.map((section) => ({
        path: section.path,
        element: <PlaceholderPage section={section} />,
      })),
      { path: '*', element: <NotFoundPage /> },
    ],
  },
]
