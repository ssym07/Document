-- document.md → Typst のための変換。
--
-- - 囲み（::: warning など）を、テンプレートの #rbox(...) に置き換える
-- - 要確認の印（.review）は、既定では外す（show-review が true なら枠を付ける）
-- - ルビ [漢字]{.ruby rt="かんじ"} を #ruby(...) にする
-- - 相互参照 @fig:xxx / @tbl:xxx / @sec:xxx を #ref(...) にする
-- - 変更履歴（--track-changes both）の挿入と削除に印を付ける
-- - 回り込みの囲み（::: {.wrap side="right"}）を、本文と画像を左右に並べる #wrap-figure(...) にする
-- - 画像だけの段落は、画像の .center / .right に合わせて置く（付いていなければ左）
-- - 図（写真・グラフ・表の画像）の大きさを決める。width="NN%" は元の文書の本文の幅に対する割合で、
--   段組みで組むときは段の幅に換算する。段に収まらない図は段をまたいでページの上に置く。
--   キャプションのある図と表は、読みやすいように段の幅（1段なら本文の 60%）より小さくしない
-- - 図の置き方は、元のページで占めていた位置（col / pos）に合わせる
--     pos="top" / "full" → 段（1段なら本文）の上、"bottom" → 下、"middle" → 本文の流れの中
--     col="span"（左右にわたる）→ 段組みでは段をまたぐ

local BOXES = {
  note = true, warning = true, danger = true, steps = true,
  sidebar = true, lead = true, pullquote = true, abstract = true,
}
local CROSSREF = { fig = true, tbl = true, sec = true, eq = true }

local show_review = false
local columns = 1
local col_ratio = 1  -- 段の幅 ÷ 本文の幅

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
  columns = tonumber(pandoc.utils.stringify(meta['reflow-columns'] or '1')) or 1
  col_ratio = tonumber(pandoc.utils.stringify(meta['reflow-col-ratio'] or '')) or ((1 - 0.03 * (columns - 1)) / columns)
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
  if el.classes:includes('box') then
    -- 文章の囲み。枠線と背景の色は元の文書に合わせる（背景は読みやすい明るさにしてある）
    local border = el.attributes.border ~= 'false'
    local bg = el.attributes.background
    local fill = (bg and bg:match('^#%x%x%x%x%x%x$')) and ('rgb("' .. bg .. '")') or 'none'
    return wrap_blocks('#panel(border: ' .. tostring(border) .. ', fill: ' .. fill .. ')', el.content)
  end
  for _, cls in ipairs(el.classes) do
    if BOXES[cls] then
      return wrap_blocks('#rbox(' .. typst_string(cls) .. ')', el.content)
    end
  end
  -- 知らない囲み（.review だけ消して ::: が残ったものなど）は外す。
  -- そのままだと #block[...] になり、中の大見出しの改ページで Typst がエラーになる
  if el.identifier == '' then
    return el.content
  end
end

local function image_side(el)
  if #el.content == 1 and el.content[1].t == 'Image' then
    local classes = el.content[1].classes
    if classes:includes('center') then return 'center' end
    if classes:includes('right') then return 'right' end
    return 'left'
  end
end

local function pct(x)
  return string.format('%d%%', math.floor(x * 100 + 0.5))
end

-- 図の幅（Typst の式）と、段をまたぐか
local function figure_size(img, captioned)
  local span_hint = img.attributes.col == 'span' and columns > 1
  local w = img.attributes.width
  local frac = w and tonumber(w:match('^([%d%.]+)%%$') or '')
  if w and not frac then
    return w, false  -- 長さ（1.5in など）はそのまま
  end
  if not frac then
    return captioned and '100%' or 'auto', false
  end
  frac = frac / 100
  if columns > 1 then
    local col = frac / col_ratio
    if col > 1.05 or span_hint then
      return pct(math.min(math.max(frac, captioned and 0.6 or 0), 1)), true
    end
    if captioned then col = math.max(col, 1) end
    return pct(math.min(col, 1)), false
  end
  if captioned then frac = math.max(frac, 0.6) end
  return pct(math.min(frac, 1)), false
end

local function image_call(img, width)
  return '#fit-image(' .. typst_string(img.src) .. ', ' .. width .. ')'
end

-- 置き方
--   mode: "top" / "bottom"（段か本文の上・下に置く）、"auto"（収まる所）、"inline"（本文の流れの中）
--   span: 段組みで段をまたぐ（上か下にしか置けない）
-- 左右の位置は元の文書に合わせる
local function place_blocks(inner, side, span, mode)
  local out = pandoc.Blocks({})
  if span and mode ~= 'bottom' then
    mode = 'top'  -- 段をまたぐ図は、ページの上か下にしか置けない
  end
  local float = mode ~= 'inline'
  if float then
    out:insert(raw_block('#place(' .. mode .. ', float: true' .. (span and ', scope: "parent"' or '') .. ', clearance: 1.2em)['))
  end
  out:insert(raw_block('#block(width: 100%)[#set align(' .. side .. ')'))
  out:extend(inner)
  out:insert(raw_block(']'))
  if float then
    out:insert(raw_block(']'))
  end
  return out
end

-- 元のページでの縦の位置（pos）から置き方を決める。pos がなければ、段組みでは収まる所に、1段組みでは流れの中に
local function placement(img, default_float)
  if show_review then
    return 'inline'  -- 要確認の枠の中ではフロートにできない
  end
  local pos = img.attributes.pos
  if pos == 'top' or pos == 'full' then return 'top' end
  if pos == 'bottom' then return 'bottom' end
  if pos == 'middle' then return 'inline' end
  return default_float and 'auto' or 'inline'
end

-- 画像だけの段落
function Para(el)
  local side = image_side(el)
  if not side then
    return nil
  end
  local img = el.content[1]
  local width, span = figure_size(img, false)
  -- 小さな画像（数式など）は本文の流れの中に置く。大きな画像は段組みならフロートにする
  local big = width == '100%' or (tonumber(width:match('^(%d+)%%$') or '0') or 0) >= 50
  return place_blocks(pandoc.Blocks({ raw_block(image_call(img, width)) }), side,
    span and not show_review, placement(img, columns > 1 and big))
end

-- キャプションのある図（画像に .table が付いていれば、表として番号を振る）
function Figure(el)
  local img
  el.content:walk({ Image = function(i) img = img or i end })
  if not img then
    return nil
  end
  local side = img.classes:includes('right') and 'right' or (img.classes:includes('left') and 'left' or 'center')
  local width, span = figure_size(img, true)
  local kind = (img.classes:includes('table') or el.classes:includes('table')) and 'table' or 'image'
  local label = el.identifier ~= '' and (' <' .. el.identifier .. '>') or ''
  local inner = pandoc.Blocks({})
  if #el.caption.long > 0 then
    inner:insert(raw_block('#figure(kind: ' .. kind .. ', caption: ['))
    inner:extend(el.caption.long)
    inner:insert(raw_block('])[' .. image_call(img, width) .. ']' .. label))
  else
    inner:insert(raw_block('#figure(kind: ' .. kind .. ')[' .. image_call(img, width) .. ']' .. label))
  end
  return place_blocks(inner, side, span and not show_review, placement(img, columns > 1))
end

-- 囲み（::: {.box}）の中の図は、段の上下へ動かさず、囲みの中のその位置に置く
local function BoxFigures(el)
  return el:walk({
    Image = function(img)
      img.attributes.pos = 'middle'
      img.attributes.col = nil
      return img
    end,
  })
end

-- ::: {.wrap side="right"} の先頭の画像を横に置き、残りの段落をその脇に流す
local function Wrap(el)
  if el.classes:includes('box') then
    return BoxFigures(el)
  end
  if not el.classes:includes('wrap') or #el.content < 2 or not image_side(el.content[1]) then
    return nil
  end
  local side = el.attributes.side == 'left' and 'left' or 'right'
  local out = pandoc.Blocks({ raw_block('#wrap-figure(' .. typst_string(side) .. ', [') })
  out:insert(pandoc.Plain(el.content[1].content))
  out:insert(raw_block('], ['))
  out:extend(pandoc.Blocks({ table.unpack(el.content, 2) }))
  out:insert(raw_block('])'))
  return out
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
  { Div = Wrap },
  { Div = Div, Span = Span, Cite = Cite, Para = Para, Figure = Figure },
}
