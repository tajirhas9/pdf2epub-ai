import { describe, expect, it } from 'vitest'
import { toChapters } from '../plugins/epub/chapters.ts'

describe('toChapters', () => {
  it('resolves fragment links whose target lands in another chapter', () => {
    const chapters = toChapters(
      [
        { key: 'p1', html: '<h1>One</h1><p>text<a id="ref-n1" href="#n1">1</a><a href="#local">x</a><span id="local"></span></p>' },
        { key: 'p2', html: '<h1>Two</h1><aside id="n1"><a href="#ref-n1">1</a></aside><a href="#missing">m</a>' },
      ],
      'Book',
    )
    expect(chapters.map((c) => c.file)).toEqual(['ch001.xhtml', 'ch002.xhtml'])
    expect(chapters[0]!.body).toContain('href="ch002.xhtml#n1"')
    expect(chapters[0]!.body).toContain('href="#local"')
    expect(chapters[1]!.body).toContain('href="ch001.xhtml#ref-n1"')
    expect(chapters[1]!.body).toContain('href="#missing"')
  })

  const brk = (label: string) =>
    `<span id="page-${label}" epub:type="pagebreak" role="doc-pagebreak" aria-label="${label}" class="pagebreak"></span>`
  const numbered = [
    { key: 'p1', html: `<section>${brk('41')}<h1>One</h1><p>runs ${brk('42')} on</p></section>` },
    { key: 'p2', html: `<section><h2>Two ${brk('A&amp;B')}parts</h2></section>` },
  ]

  it('keeps page breaks empty by default', () => {
    const [ch] = toChapters(numbered, 'Book')
    expect(ch!.body).toContain(brk('42'))
    expect(ch!.body).not.toContain('[42]')
  })

  it('prints page numbers in the text when asked, but not in the table of contents', () => {
    const [ch] = toChapters(numbered, 'Book', { pageNumbers: true })
    expect(ch!.body).toMatch(/runs <span id="page-42"[^>]* class="pagebreak page-number">\[42\]<\/span> on/)
    expect(ch!.body).toContain('>[A&amp;B]</span>')
    expect(ch!.toc.map((t) => t.text)).toEqual(['One', 'Two parts'])
    expect(ch!.pages.map((p) => p.label)).toEqual(['41', '42', 'A&B'])
  })
})
