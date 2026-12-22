// Пакет без своих типов, а @types/plotly.js описывают другую мажорную версию.
// Нужна узкая часть: нарисовать готовую фигуру с бэкенда и убрать её.
declare module 'plotly.js-dist-min' {
  interface PlotlyApi {
    react: (
      node: HTMLElement,
      data: unknown[],
      layout: Record<string, unknown>,
      config: Record<string, unknown>,
    ) => Promise<unknown>
    purge: (node: HTMLElement) => void
  }
  const Plotly: PlotlyApi
  export default Plotly
}
