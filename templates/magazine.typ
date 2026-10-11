// 雑誌：大きなタイトル、クレジット、リード文、1段組み、末尾に署名
${ reflow.typ() }

#show: reflow-base
#set page(margin: (x: 2.6cm, top: 2.4cm, bottom: 2.4cm))
#set par(first-line-indent: (amount: 1em, all: true), leading: 0.95em)
#show heading: set text(size: 1.05em)
#show heading: set block(above: 2em, below: 1em)
#show figure: set block(above: 1.6em, below: 1.6em)

$if(title)$
#block(width: 100%, below: 1.2em)[
  #set par(first-line-indent: 0pt, leading: 0.6em)
  #text(font: reflow-config.sans, size: 2.4em, weight: "black")[$title$]
$if(subtitle)$
  #v(0.5em)
  #text(font: reflow-config.sans, size: 1.2em)[$subtitle$]
$endif$
]
$endif$
$if(author)$
#block(below: 1.6em)[
  #set text(size: 0.85em, font: reflow-config.sans, fill: luma(35%))
  文：$for(author)$$author$$sep$、$endfor$$if(photographer)$#h(1.5em)写真：$for(photographer)$$photographer$$sep$、$endfor$$endif$
]
$endif$

$body$

$if(byline)$
#v(2em)
#align(right, text(size: 0.9em, font: reflow-config.sans)[$byline$])
$endif$
