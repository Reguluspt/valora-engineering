import { expect, test } from "vitest";
import { integerVnd } from "../b07Prices";

test("preserves units through the VND ceiling", () => {
  expect(integerVnd("15.500,499999999999999999")).toBe("15500");
  expect(integerVnd("15.500,5")).toBe("15501");
  expect(integerVnd("9007199254740993,5")).toBe("9007199254740994");
  for (const bad of ["", "0", "-4", "1e7", "2.50", "999999999999999999,5"])
    expect(integerVnd(bad)).toBeNull();
});
