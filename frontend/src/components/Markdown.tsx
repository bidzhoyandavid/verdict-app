import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'

const COMPONENTS: Components = {
  code: ({ children }) => <code className="rounded bg-muted px-1 py-0.5 text-xs">{children}</code>,
  pre: ({ children }) => (
    <pre className="overflow-x-auto rounded-md bg-muted p-2 text-xs">{children}</pre>
  ),
  table: ({ children }) => (
    <div className="overflow-x-auto">
      <table className="text-left text-xs [&_td]:border [&_td]:px-2 [&_td]:py-1 [&_th]:border [&_th]:px-2 [&_th]:py-1">
        {children}
      </table>
    </div>
  ),
}

/**
 * Ответ ассистента с разметкой. HTML из текста не исполняется, а картинки и
 * ссылки отключены: текст пишет модель, и адрес в нём мог бы увести данные
 * чата наружу. Вместо ссылки остаётся её текст.
 */
export function Markdown({ children }: { children: string }) {
  return (
    <div className="space-y-2 text-sm [&_h1]:font-semibold [&_h2]:font-semibold [&_h3]:font-semibold [&_li]:ml-5 [&_ol]:list-decimal [&_p]:whitespace-pre-line [&_ul]:list-disc">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        disallowedElements={['img', 'a']}
        unwrapDisallowed
        components={COMPONENTS}
      >
        {children}
      </ReactMarkdown>
    </div>
  )
}
