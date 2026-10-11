// 論文：2段組み、タイトルと概要は段をまたぐ
${ reflow.typ() }

#show: reflow-base
#set page(columns: reflow-config.columns, margin: (x: 1.8cm, y: 2cm))
#set columns(gutter: 1.5em)
#set par(first-line-indent: (amount: 1em, all: true))
#show heading: set text(size: 1em)
#show heading.where(level: 1): set text(size: 1.1em)

#place(top + center, float: true, scope: "parent", clearance: 2em)[
$if(title)$
  #text(font: reflow-config.sans, size: 1.6em, weight: "bold")[$title$]
$endif$
$if(subtitle)$
  #v(0.3em)
  #text(size: 1.1em)[$subtitle$]
$endif$
$if(author)$
  #v(0.8em)
  $for(author)$$author$$sep$#h(1.5em)$endfor$
$endif$
$if(date)$
  #v(0.3em)
  #text(size: 0.9em)[$date$]
$endif$
$if(abstract)$
  #v(1em)
  #block(width: 85%)[
    #set align(left)
    #set text(size: 0.92em)
    #text(font: reflow-config.sans, weight: "bold")[概要]
    #h(0.5em)
    $abstract$
  ]
$endif$
]

#reflow-toc()

$body$
