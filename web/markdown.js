"use strict";

// Render completed replies as a small Markdown subset. Only known element names
// are created; HTML, URLs and image syntax always remain plain text.
function renderMarkdown(target, text) {
  const result = document.createDocumentFragment();
  const lines = text.replace(/\r\n?/g, "\n").split("\n");

  // Small, display-only subset. If any command is unknown, retain the entire
  // source including its delimiters instead of producing a partial equation.
  const symbols = {
    times:"×", div:"÷", cdot:"·", pm:"±", le:"≤", leq:"≤", ge:"≥", geq:"≥",
    ne:"≠", neq:"≠", approx:"≈", pi:"π", infty:"∞", "%":"%"
  };
  function equation(raw, display) {
    const value = raw.trim()
      .replace(/\\([a-zA-Z]+|%)/g, (word, name) => Object.hasOwn(symbols, name) ? symbols[name] : word)
      .replace(/\^(?:\{([+-]?\d{1,4})\}|(\d)(?!\d))/g, (_, braced, single) =>
        Array.from(braced || single, c => "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻"["0123456789+-".indexOf(c)]).join(""));
    if (!/^[a-zA-Z\d\s.,+\-*/%=()<>×÷·±≤≥≠≈π∞⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+$/.test(value)
        || /[a-zA-Z]{2}/.test(value) || !/[a-zA-Z\dπ∞]/.test(value)
        || /[.,+\-*/=<>×÷·±≤≥≠≈]$/.test(value)) return null;
    return el("span", display ? "md-math display" : "md-math", value);
  }

  function inline(node, source) {
    let marker = "", bold = null, from = 0;
    // Consume code spans before looking for emphasis inside them. No recursive
    // parsing, even for unclosed or arbitrarily nested formatting.
    const tokens = /\\[\\*_|\x60]|\x60[^\x60]+\x60|\$\$[^$\x60]{1,512}\$\$|(?<![\\$])\$[^$\x60]{1,512}\$(?![$\d])|\\\([^\x60]{1,512}?\\\)|\\\[[^\x60]{1,512}?\\\]|\*\*|__/g;
    for (const match of source.matchAll(tokens)) {
      const token = match[0];
      const current = bold || node;
      if (from < match.index) current.append(source.slice(from, match.index));
      if (token[0] === "$" || token.startsWith("\\(") || token.startsWith("\\[")) {
        const display = token.startsWith("$$") || token.startsWith("\\[");
        const size = token[0] === "\\" || display ? 2 : 1;
        current.append(equation(token.slice(size, -size), display) || token);
      } else if (token[0] === "\\") current.append(token[1]);
      else if (token[0] === "\x60") current.append(el("code", "", token.slice(1, -1)));
      else if (!bold) {
        marker = token;
        bold = el("strong");
      } else if (token === marker) {
        node.append(bold.hasChildNodes() ? bold : marker + token);
        bold = null;
      } else current.append(token);
      from = match.index + token.length;
    }
    if (bold) {
      node.append(marker);
      while (bold.firstChild) node.append(bold.firstChild);
    }
    if (from < source.length) node.append(source.slice(from));
  }

  function cells(row) {
    const values = [];
    let start = 0;
    for (const match of row.matchAll(/\\[\\|]|\x60[^\x60]+\x60|\|/g)) {
      if (match[0] !== "|") continue;
      if (match.index) values.push(row.slice(start, match.index).trim());
      start = match.index + 1;
    }
    if (start === 0) return null;
    if (start < row.length) values.push(row.slice(start).trim());
    return values;
  }

  function table(index, headings, separators) {
    const align = separators.map(rule => {
      if (!rule.endsWith(":")) return "";
      return rule.startsWith(":") ? "md-center" : "md-right";
    });
    const frame = el("div", "md-table");
    frame.tabIndex = 0;
    frame.setAttribute("role", "region");
    frame.setAttribute("aria-label", "답변 표");
    const grid = el("table"), head = el("thead"), body = el("tbody");
    function row(values, tag) {
      const tr = el("tr");
      values.forEach((value, i) => {
        const cell = el(tag, align[i]);
        if (tag === "th") cell.scope = "col";
        inline(cell, value);
        tr.append(cell);
      });
      return tr;
    }
    head.append(row(headings, "th"));
    index += 2;
    while (index < lines.length) {
      const values = cells(lines[index].trim());
      if (!values?.length) break;
      body.append(row(values, "td"));
      index++;
    }
    grid.append(head, body);
    frame.append(grid);
    result.append(frame);
    return index;
  }

  function snippet(index, fence, info) {
    const start = ++index;
    while (index < lines.length) {
      const end = /^(\x60{3,}|~{3,})$/.exec(lines[index].trim());
      if (end && end[1][0] === fence[0] && end[1].length >= fence.length) break;
      index++;
    }
    // An unfinished fence extends to the end of the reply.
    const code = lines.slice(start, index).join("\n");
    const block = el("div", "snippet"), header = el("header");
    header.append(el("span", "", info.trim() || "코드"), copyButton(code));
    const pre = el("pre", "", code);
    pre.tabIndex = 0;
    block.append(header, pre);
    result.append(block);
    return index + 1;
  }

  const lists = [];
  let paragraph = null;
  for (let i = 0; i < lines.length;) {
    const raw = lines[i], line = raw.trim();
    if (!line) {
      paragraph = null;
      i++;
      continue;
    }
    const fence = /^(\x60{3,}|~{3,})(.*)$/.exec(line);
    const rule = /^([-*_])(?:[ \t]*\1){2,}$/.test(line);
    const item = !rule && /^([ \t]*)([-*+]|\d{1,9}[.)])[ \t]+/.exec(raw);
    if (item) {
      paragraph = null;
      const indent = item[1].replaceAll("\t", "    ").length;
      const tag = item[2].length === 1 ? "ul" : "ol";
      while (lists.length && lists.at(-1).indent > indent) lists.pop();
      if (lists.at(-1)?.indent === indent && lists.at(-1).tag !== tag) lists.pop();
      if (lists.at(-1)?.indent !== indent && lists.length < 8) {
        const list = el(tag);
        if (tag === "ol") list.start = parseInt(item[2], 10);
        (lists.at(-1)?.list.lastElementChild || result).append(list);
        lists.push({list, tag, indent});
      }
      const li = el("li");
      inline(li, raw.slice(item[0].length));
      lists.at(-1).list.append(li);
      i++;
      continue;
    }
    lists.length = 0;
    const title = /^(#{1,6})[ \t]+/.exec(line);
    if (fence) {
      i = snippet(i, fence[1], fence[2]);
    } else if ((line === "$$" || line === "\\[") && lines[i + 2]?.trim() === (line === "$$" ? "$$" : "\\]")) {
      result.append(equation(lines[i + 1], true) || el("p", "", lines.slice(i, i + 3).join("\n")));
      i += 3;
    } else if (rule) {
      result.append(el("hr"));
      i++;
    } else if (title) {
      const heading = el("h" + title[1].length);
      inline(heading, line.slice(title[0].length));
      result.append(heading);
      i++;
    } else if (line.startsWith(">")) {
      const quote = el("blockquote");
      while (i < lines.length && lines[i].trimStart().startsWith(">")) {
        if (quote.hasChildNodes()) quote.append(el("br"));
        inline(quote, lines[i++].trimStart().slice(1).trimStart());
      }
      result.append(quote);
    } else {
      const separators = line.includes("|") && i + 1 < lines.length && cells(lines[i + 1].trim());
      const headings = separators?.length && separators.every(cell => /^:?-+:?$/.test(cell)) && cells(line);
      if (headings && headings.length === separators.length) {
        i = table(i, headings, separators);
      } else {
        if (!paragraph) {
          paragraph = el("p");
          result.append(paragraph);
        } else paragraph.append(el("br"));
        inline(paragraph, raw);
        i++;
        continue;
      }
    }
    paragraph = null;
  }
  target.replaceChildren(result);
}
