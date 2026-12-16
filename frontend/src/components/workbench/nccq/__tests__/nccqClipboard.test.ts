import { describe, expect, test } from "vitest";
import { mapPaste, parseTsv, parseVnd } from "../nccqClipboard";

describe("Vietnamese VND input", () => {
  test.each([["7", "7"], ["1.234,00 VND", "1234"], ["10,0₫", "10"], ["999999999999999999", "999999999999999999"]])(
    "preserves exact %s", (value, amount) => expect(parseVnd(value)).toBe(amount));
  test.each(["-7", "+7", "0", "1e3", "1,01", "1,000", "1 000", "1.00", "7 USD", "=5+2", "1000000000000000000"])(
    "rejects %s", value => expect(() => parseVnd(value)).toThrow());
});

describe("rectangular clipboard mapping", () => {
  test("preserves an empty cell as no operation", () => {
    expect(parseTsv("100\t\t110\r\n200\t210\t220\r\n")).toEqual([["100", null, "110"], ["200", "210", "220"]]);
    expect(mapPaste(parseTsv("103"), [["issuer-a", "issuer-b", "issuer-c"]], 0, 1, () => true))
      .toEqual([{ cell: "issuer-b", amount: "103" }]);
  });

  test("validates the complete 150 by 3 rectangle", () => {
    const source = Array(150).fill("100\t105\t110").join("\n");
    const targets = Array.from({ length: 150 }, (_, row) => [0, 1, 2].map(column => ({ row, column })));
    const mapped = mapPaste(parseTsv(source), targets, 0, 0, () => true);
    expect(mapped).toHaveLength(450);
    expect(mapped[449]).toEqual({ cell: { row: 149, column: 2 }, amount: "110" });
  });

  test.each(["10\t20", "10\t20\t30\n10", "Giá\n10", "=2+2", "10\t20\t30\t40"])(
    "rejects the whole %s paste", value => expect(() => parseTsv(value)).toThrow());

  test("rejects a rectangle spanning a protected or missing cell, including blank input", () => {
    const rectangle = parseTsv("100\t\t110");
    expect(() => mapPaste(rectangle, [[1, 2, 3]], 0, 0, cell => cell !== 2)).toThrow();
    expect(() => mapPaste(rectangle, [[1, 2, 3]], 0, 1, () => true)).toThrow();
  });
});
