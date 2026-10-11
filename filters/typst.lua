-- document.md → Typst のための変換。
--
-- - 囲み（::: warning など）を、テンプレートの #rbox(...) に置き換える
-- - 要確認の印（.review）は、既定では外す（show-review が true なら枠を付ける）
-- - ルビ [漢字]{.ruby rt="かんじ"} を #ruby(...) にする
-- - 相互参照 @fig:xxx / @tbl:xxx / @sec:xxx を #ref(...) にする
-- - 変更履歴（--track-changes both）の挿入と削除に印を付ける

local BOXES = {
  note = true, warning = true, danger = true, steps = true,
  sidebar = true, lead = true, pullquote = true, abstract = true,
}
local CROSSREF = { fig = true, tbl = true, sec = true, eq = true }

local show_review = false

local function typst_string(s)
  return '"' .. s:gsub('\\', '\\\\'):gsub('"', '\\"') .. '"'
end

local function raw_block(s) return pandoc.RawBlock('typst', s) end
local function raw_inline(s) return pandoc.RawInline('typst', s) end

local function wrap_blocks(open, blocks)
  local out = pandoc.Blocks({ raw_block(open .. '[') })
  out:extend(blocks)
  out:insert(raw_block(']'))
  return out
end

local function wrap_inlines(open, inlines)
  local out = pandoc.Inlines({ raw_inline(open .. '[') })
  out:extend(inlines)
  out:insert(raw_inline(']'))
  return out
end

function Meta(meta)
  show_review = meta['show-review'] == true
    or (type(meta['show-review']) ~= 'nil' and pandoc.utils.stringify(meta['show-review']) == 'true')
end

function Div(el)
  if el.classes:includes('review') then
    if show_review then
      return wrap_blocks('#review(' .. typst_string(el.attributes.reason or '') .. ')', el.content)
    end
    return el.content
  end
  for _, cls in ipairs(el.classes) do
    if BOXES[cls] then
      return wrap_blocks('#rbox(' .. typst_string(cls) .. ')', el.content)
    end
  end
end

function Span(el)
  if el.classes:includes('ruby') and el.attributes.rt then
    return wrap_inlines('#ruby(' .. typst_string(el.attributes.rt) .. ')', el.content)
  end
  if el.classes:includes('review') then
    if show_review then
      return wrap_inlines('#review-inline(' .. typst_string(el.attributes.reason or '') .. ')', el.content)
    end
    return el.content
  end
  if el.classes:includes('insertion') then
    return wrap_inlines('#tracked-insertion', el.content)
  end
  if el.classes:includes('deletion') then
    return wrap_inlines('#tracked-deletion', el.content)
  end
end

function Cite(el)
  local out = pandoc.Inlines({})
  for i, c in ipairs(el.citations) do
    local prefix = c.id:match('^(%a+):')
    if i > 1 then out:insert(pandoc.Str(', ')) end
    if prefix and CROSSREF[prefix] then
      out:insert(raw_inline('#ref(label(' .. typst_string(c.id) .. '))'))
    else
      -- 参考文献の処理は v0.1 の範囲外。キーをそのまま出す
      out:insert(pandoc.Str('[' .. c.id .. ']'))
    end
  end
  return out
end

return {
  { Meta = Meta },
  { Div = Div, Span = Span, Cite = Cite },
}
