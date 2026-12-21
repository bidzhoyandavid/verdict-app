import { type TestCard, useReview } from '@/api/tests'

import { PlanHistory } from './PlanHistory'
import { PlanPanel } from './PlanPanel'

/** Действующий план только для чтения и его история: общее у S16 и S10. */
export function ApprovedPlan({ test }: { test: TestCard }) {
  const review = useReview(test.id)
  return (
    <>
      <PlanPanel test={test} canEdit={false} edits={{}} onEdits={() => undefined} />
      <PlanHistory test={test} approvals={review.data?.approvals ?? []} />
    </>
  )
}
