// マニュアル：表紙の見出し、目次、番号付きの見出し、注意や警告の囲み
${ reflow.typ() }

#show: reflow-base
#set par(first-line-indent: 0pt)
// 大見出しごとに改ページする。最初の大見出しは、タイトルと同じページに置く（タイトルだけのページを作らない）
#show heading.where(level: 1, outlined: true): it => {
  context if query(heading.where(level: 1, outlined: true).before(here())).len() > 1 { pagebreak(weak: true) }
  block(width: 100%, stroke: (bottom: 1pt), inset: (bottom: 0.4em), below: 1.2em, it)
}

$if(title)$
#block(width: 100%, inset: (y: 2em))[
  #set align(center)
  #set par(justify: false)
  #set text(font: reflow-config.sans)
  #text(size: 2em, weight: "bold")[$title$]
$if(subtitle)$
  #v(0.4em)
  #text(size: 1.2em)[$subtitle$]
$endif$
$if(date)$
  #v(1em)
  #text(size: 0.9em)[$date$]
$endif$
]
$endif$

#reflow-toc()

$body$
