// マニュアル：表紙の見出し、目次、番号付きの見出し、注意や警告の囲み
${ reflow.typ() }

#show: reflow-base
#set par(first-line-indent: 0pt)
// 大見出しには下線を引く。改ページはしない（短い章で、見出しと数行だけのページができるため）
#show heading.where(level: 1, outlined: true): it => {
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
