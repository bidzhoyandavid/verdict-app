/** Заголовок экрана теста: номер GR-001 отдельной строкой, чтобы его можно было скопировать. */
export function TestTitle({ test }: { test: { code: string | null; name: string } }) {
  return (
    <>
      {test.code ? <TestCode code={test.code} /> : null}
      <h1 className="font-serif text-2xl font-semibold">{test.name}</h1>
    </>
  )
}

export function TestCode({ code }: { code: string }) {
  return <p className="font-mono text-xs font-medium text-muted-foreground">{code}</p>
}
