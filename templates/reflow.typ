// Reflow の共通定義。各テンプレートが Pandoc の partial として読み込む。
// （Pandoc のテンプレートとして処理されるので、ここではドル記号を使わない）

#let reflow-config = (
  lang: "$if(lang)$$lang$$else$ja$endif$",
  paper: "$paper$",
  fontsize: $fontsize$,
  columns: $columns$,
  serif: $serif-fonts$,
  sans: $sans-fonts$,
  numbered-headings: $numbered-headings$,
  numbered-figures: $numbered-figures$,
  numbered-tables: $numbered-tables$,
  toc: $toc-enabled$,
  toc-depth: $toc-depth$,
)

// --- Pandoc の出力が使う定義 -------------------------------------------------

#let horizontalRule = line(start: (25%, 0%), end: (75%, 0%))
#let divider = if "divider" in std { divider } else { horizontalRule }

// --- 囲み --------------------------------------------------------------------

#let reflow-callouts = (
  note: (accent: rgb("#2f6db5"), fill: rgb("#eef4fb"), label: "メモ"),
  warning: (accent: rgb("#b7791f"), fill: rgb("#fff8e6"), label: "注意"),
  danger: (accent: rgb("#c0392b"), fill: rgb("#fdecea"), label: "警告"),
)

#let callout(kind, body) = {
  let c = reflow-callouts.at(kind)
  block(
    width: 100%, breakable: true, fill: c.fill, radius: 2pt,
    stroke: (left: 3pt + c.accent), inset: (x: 10pt, y: 8pt),
  )[
    #block(below: 0.6em, text(font: reflow-config.sans, weight: "bold", size: 0.9em, fill: c.accent)[#c.label])
    #body
  ]
}

#let rbox(kind, body) = {
  if kind in reflow-callouts {
    callout(kind, body)
  } else if kind == "steps" {
    block(width: 100%, breakable: true, inset: (left: 4pt, y: 4pt))[
      #block(below: 0.6em, text(font: reflow-config.sans, weight: "bold", size: 0.9em)[手順])
      #set enum(numbering: n => box(
        fill: luma(30%), radius: 50%, inset: (x: 0.35em, y: 0.15em),
        text(fill: white, size: 0.8em, weight: "bold", font: reflow-config.sans, str(n)),
      ))
      #body
    ]
  } else if kind == "sidebar" {
    block(
      width: 100%, breakable: true, fill: luma(96%), radius: 2pt,
      stroke: 0.5pt + luma(70%), inset: 10pt,
    )[
      #set text(size: 0.92em)
      #body
    ]
  } else if kind == "lead" {
    block(width: 100%, below: 1.6em)[
      #set text(font: reflow-config.sans, size: 1.12em, weight: "medium")
      #set par(first-line-indent: 0pt)
      #body
    ]
  } else if kind == "pullquote" {
    block(width: 100%, inset: (x: 1.5em, y: 0.8em), stroke: (top: 1pt, bottom: 1pt))[
      #set align(center)
      #set text(font: reflow-config.sans, size: 1.3em, style: "italic", weight: "medium")
      #set par(first-line-indent: 0pt)
      #body
    ]
  } else if kind == "abstract" {
    block(width: 100%, inset: (x: 1.5em), below: 1.5em)[
      #align(center, text(font: reflow-config.sans, weight: "bold")[概要])
      #set text(size: 0.92em)
      #body
    ]
  } else {
    body
  }
}

// --- 図 ----------------------------------------------------------------------

// 図の画像。縦に長すぎる図（系統樹など）は、ページに残りの本文や図が入るように、
// 縦横比を保ったまま max-height まで縮める（はみ出しと、本文との重なりを防ぐ）
#let fit-image(src, width, max-height: 14cm) = layout(size => {
  let img = image(src, width: width)
  if measure(img, width: size.width).height > max-height {
    image(src, height: max-height)
  } else {
    img
  }
})

// --- 回り込み ------------------------------------------------------------------

// 画像を左右どちらかに置き、本文をその脇に流す（Wordの「四角」の回り込みの代わり）。
// 画像が置き場所の幅の半分を超えるとき（2段組みの段など）は、脇の本文が細くなりすぎて
// 文字が溢れるので、回り込みにせず、画像 → 本文の順に縦に並べる
#let wrap-figure(side, fig, body) = layout(size => {
  if measure(fig).width > size.width * 0.5 {
    block(width: 100%, align(if side == "left" { left } else { right }, fig))
    body
  } else {
    let cells = if side == "left" { (fig, body) } else { (body, fig) }
    block(width: 100%, grid(
      columns: if side == "left" { (auto, 1fr) } else { (1fr, auto) },
      column-gutter: 1.2em,
      ..cells,
    ))
  }
})

// --- 文章の囲み ----------------------------------------------------------------

// 元の文書で枠や色の背景に囲まれていた区画（教科書の例題やコラムなど）
#let panel(border: true, fill: none, body) = block(
  width: 100%, breakable: true, inset: (x: 10pt, y: 8pt), radius: 2pt, above: 1.2em, below: 1.2em,
  stroke: if border { 0.6pt + luma(40%) } else { none },
  fill: fill,
)[
  #set par(first-line-indent: 0pt)
  #body
]

// --- 要確認の印（show-review: true のときだけ使われる） --------------------------

#let review(reason, body) = block(
  width: 100%, breakable: true, stroke: (paint: rgb("#d33"), thickness: 0.7pt, dash: "dashed"),
  inset: 6pt,
)[
  #place(top + right, dx: 4pt, dy: -10pt,
    box(fill: white, inset: (x: 2pt), text(size: 7pt, fill: rgb("#d33"), font: reflow-config.sans, "要確認: " + reason)))
  #body
]

#let review-inline(reason, body) = highlight(fill: rgb("#ffe3e3"), body)

#let tracked-insertion(body) = underline(stroke: rgb("#1a7f37"), text(fill: rgb("#1a7f37"), body))
#let tracked-deletion(body) = strike(stroke: rgb("#d33"), text(fill: rgb("#d33"), body))

// --- ルビ ---------------------------------------------------------------------

// ルビのある行だけ、行の間が少し広がる（Wordと同じ）
#let ruby(rt, body) = context {
  let rt-content = text(size: 0.5em, rt)
  let w = calc.max(measure(body).width, measure(rt-content).width)
  box(width: w, stack(dir: ttb, spacing: 0.15em, align(center, rt-content), align(center, body)))
}

// --- 共通の体裁 ------------------------------------------------------------------

#let reflow-base(body) = {
  set page(paper: reflow-config.paper, numbering: "1")
  set text(lang: reflow-config.lang, font: reflow-config.serif, size: reflow-config.fontsize)
  set par(justify: true, leading: 0.8em, spacing: 1.2em)
  // 見出しは、どのレベルも同じ大きさ（本文と見出しの2種類）。階層は番号と目次で表す
  show heading: set text(font: reflow-config.sans, weight: "bold", size: 1.15em)
  // 見出しは左詰め。両端揃えにすると、2行になった見出しの単語の間が引き伸ばされる
  show heading: set align(left)
  show heading: set par(justify: false)
  show heading: set block(above: 1.6em, below: 0.9em)
  show raw: set text(font: ("Menlo", "DejaVu Sans Mono") + reflow-config.sans)
  set heading(numbering: if reflow-config.numbered-headings { "1.1" } else { none })
  show figure.where(kind: image): set figure(numbering: if reflow-config.numbered-figures { "1" } else { none })
  show figure.where(kind: table): set figure(numbering: if reflow-config.numbered-tables { "1" } else { none })
  show figure.where(kind: table): set figure.caption(position: top)
  set table(inset: 6pt, stroke: 0.5pt + luma(60%))
  show table.cell.where(y: 0): set text(font: reflow-config.sans, weight: "bold")
  show figure.caption: set text(size: 0.9em)
  show figure.caption: set align(left)  // キャプションは左詰め
  set figure.caption(separator: "　")
  set footnote.entry(separator: line(length: 30%, stroke: 0.5pt))
  show link: set text(fill: rgb("#1f5fa8"))
  // 番号のない見出しや図表を参照したときは、見出しの文字やキャプションを出す
  show ref: it => {
    let el = it.element
    if el == none or el.at("numbering", default: "x") != none {
      it
    } else if el.func() == heading {
      link(el.location(), el.body)
    } else if el.func() == figure and el.caption != none {
      link(el.location(), [#el.supplement「#el.caption.body」])
    } else if el.func() == figure {
      link(el.location(), el.supplement)
    } else {
      it
    }
  }
  body
}

// 目次。見出しが1つ以下なら出さない（目次だけの1ページになるため）
#let reflow-toc() = if reflow-config.toc {
  context if query(heading.where(outlined: true)).len() > 1 {
    outline(depth: reflow-config.toc-depth)
    pagebreak(weak: true)
  }
}
