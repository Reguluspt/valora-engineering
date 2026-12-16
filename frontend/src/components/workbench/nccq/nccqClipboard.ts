export type ClipboardRectangle = ReadonlyArray<ReadonlyArray<string | null>>;

export function parseVnd(value: string): string | null {
  const text = value.trim();
  if (!text) return null;
  const match = /^(\d+|\d{1,3}(?:\.\d{3})+)(?:,00?)?(?:[ \u00a0]?(?:₫|đ|VND))?$/u.exec(text);
  if (!match) throw new Error("Giá phải là số nguyên dương bằng VND.");
  const amount = match[1].replace(/\./g, "").replace(/^0+(?=\d)/, "");
  if (!/^[1-9][0-9]{0,17}$/.test(amount)) throw new Error("Giá nằm ngoài phạm vi cho phép.");
  return amount;
}

function rectangle(source: string[][]): ClipboardRectangle {
  const width = source[0]?.length;
  if ((width !== 1 && width !== 3) || source.length > 150 || source.some(row => row.length !== width)) {
    throw new Error("Chỉ dán vùng chữ nhật từ 1 đến 150 dòng, có 1 hoặc 3 cột.");
  }
  return source.map(row => row.map(parseVnd));
}

export function parseTsv(text: string): ClipboardRectangle {
  if (text.length > 32_768 || text.includes("\0")) throw new Error("Dữ liệu dán vượt giới hạn.");
  const lines = text.replace(/\r\n?/g, "\n").replace(/\n$/, "").split("\n");
  return rectangle(lines.map(row => row.split("\t")));
}

const passive = new Set([
  "TABLE", "THEAD", "TBODY", "TFOOT", "TR", "TD", "COLGROUP", "COL", "P", "SPAN", "B", "I", "U", "BR",
  "DIV", "FONT", "META", "STYLE", "TITLE", "O:P"
]);

const activeValue = /url\s*\(|@import|expression\s*\(/i;
const officeMetadata = new Set(["file-list", "main-file", "themedata", "colorschememapping"]);

export function parseWordTable(html: string, documentRoot: Document = document): ClipboardRectangle {
  if (!html || html.length > 1_000_000) throw new Error("Dữ liệu Word vượt giới hạn.");
  const template = documentRoot.createElement("template");
  template.innerHTML = html;
  for (const element of Array.from(template.content.querySelectorAll("*"))) {
    // Office includes local file links beside the clipboard fragment. The template stays inert.
    if (element.tagName === "LINK" && officeMetadata.has(element.getAttribute("rel")?.toLowerCase() || "")
        && !element.closest("table") && Array.from(element.attributes).every(attr => ["rel", "href", "id"].includes(attr.name))
        && /^file:\/\//i.test(element.getAttribute("href") || "")) continue;
    if (!passive.has(element.tagName)) throw new Error("Bảng chứa định dạng hoặc nội dung không được hỗ trợ.");
    if (Array.from(element.attributes).some(attr => /^on|^src|href$|(^|:)(?:fmla|formula)$/i.test(attr.name)
        || (/^(rowspan|colspan)$/i.test(attr.name) && attr.value !== "1") || activeValue.test(attr.value))) {
      throw new Error("Bảng chứa ô gộp hoặc nội dung không an toàn.");
    }
    if ((element.tagName === "STYLE" && activeValue.test(element.textContent || ""))
        || (element.tagName === "META" && element.getAttribute("http-equiv")?.toLowerCase() === "refresh")) {
      throw new Error("Bảng chứa nội dung không an toàn.");
    }
  }
  const tables = template.content.querySelectorAll("table");
  if (tables.length !== 1 || tables[0].querySelector("thead, tfoot, th")) throw new Error("Cần một bảng dữ liệu không có tiêu đề.");
  const rows = Array.from(tables[0].rows, row => Array.from(row.cells, cell => cell.textContent || ""));
  return rectangle(rows);
}

export function mapPaste<T>(rectangle: ClipboardRectangle, rows: ReadonlyArray<ReadonlyArray<T>>,
  rowStart: number, columnStart: number, canEdit: (cell: T) => boolean): Array<{cell: T; amount: string}> {
  const changes: Array<{cell: T; amount: string}> = [];
  for (const [rowDelta, row] of rectangle.entries()) {
    for (const [columnDelta, amount] of row.entries()) {
      const cell = rows[rowStart + rowDelta]?.[columnStart + columnDelta];
      if (cell === undefined || !canEdit(cell)) throw new Error("Vùng dán vượt nhóm hoặc chứa ô chỉ đọc.");
      if (amount !== null) changes.push({cell, amount});
    }
  }
  return changes;
}
