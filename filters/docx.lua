-- document.md → docx のための変換。
--
-- - 囲み（::: warning など）を、プロファイルの style_map の逆引きで Word のスタイルに戻す
-- - 要確認の印（.review）は外す
-- - ルビは「漢字（かんじ）」にする
-- - 図と表に番号を振り、@fig:xxx / @tbl:xxx / @sec:xxx を「図1」「表1」や見出しの文字にする

local styles = {}
local numbered = { fig = true, tbl = true }
local labels = {}  -- id → 参照したときの文字

local CLASS_DEFAULT_STYLE = {
  note = 'Note', warning = 'Warning', danger = 'Danger', steps = 'Steps',
  sidebar = 'Sidebar', lead = 'Lead', pullquote = 'Pull Quote', abstract = 'Abstract',
}

local function read_meta(meta)
  local raw = meta['reflow-styles']
  if raw then
    local ok, decoded = pcall(pandoc.json.decode, pandoc.utils.stringify(raw))
    if ok and type(decoded) == 'table' then styles = decoded end
  end
  numbered.fig = pandoc.utils.stringify(meta['reflow-numbered-figures'] or 'true') == 'true'
  numbered.tbl = pandoc.utils.stringify(meta['reflow-numbered-tables'] or 'true') == 'true'
end

local function caption_prefix(caption, text)
  if #caption.long == 0 then
    caption.long = pandoc.Blocks({ pandoc.Plain({ pandoc.Str(text) }) })
  else
    local first = caption.long[1]
    if first.content then
      first.content:insert(1, pandoc.Str(text .. '　'))
    end
  end
  return caption
end

-- 1回目の走査：図、表、見出しに番号と参照用の文字を割り当てる
local function number(doc)
  local fig, tbl = 0, 0
  doc:walk({
    Figure = function(el)
      fig = fig + 1
      if el.identifier ~= '' then labels[el.identifier] = numbered.fig and ('図' .. fig) or '図' end
    end,
    Table = function(el)
      tbl = tbl + 1
      if el.identifier ~= '' then labels[el.identifier] = numbered.tbl and ('表' .. tbl) or '表' end
    end,
    Header = function(el)
      if el.identifier ~= '' then labels[el.identifier] = pandoc.utils.stringify(el.content) end
    end,
  })
end

local fig_n, tbl_n = 0, 0

local function Figure(el)
  fig_n = fig_n + 1
  if numbered.fig then el.caption = caption_prefix(el.caption, '図' .. fig_n) end
  return el
end

local function Table(el)
  tbl_n = tbl_n + 1
  if numbered.tbl and #el.caption.long > 0 then el.caption = caption_prefix(el.caption, '表' .. tbl_n) end
  return el
end

local function Div(el)
  if el.classes:includes('review') then return el.content end
  for _, cls in ipairs(el.classes) do
    local style = styles[cls] or CLASS_DEFAULT_STYLE[cls]
    if style then
      el.attributes['custom-style'] = style
      return el
    end
  end
end

local function Span(el)
  if el.classes:includes('ruby') and el.attributes.rt then
    local out = pandoc.Inlines(el.content)
    out:insert(pandoc.Str('（' .. el.attributes.rt .. '）'))
    return out
  end
  if el.classes:includes('review') then return el.content end
end

local function Cite(el)
  local out = pandoc.Inlines({})
  for i, c in ipairs(el.citations) do
    if i > 1 then out:insert(pandoc.Str('、')) end
    out:insert(pandoc.Str(labels[c.id] or ('[' .. c.id .. ']')))
  end
  return out
end

function Pandoc(doc)
  read_meta(doc.meta)
  number(doc)
  return doc:walk({ Figure = Figure, Table = Table, Div = Div, Span = Span, Cite = Cite })
end
