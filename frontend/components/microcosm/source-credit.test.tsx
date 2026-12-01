import { expect, test } from "bun:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { SourceCredit } from "./source-credit";

const CREDIT =
  "EUROMOD J2.0+ figures published by the JRC and the French EUROMOD national team in " +
  "EUROMOD Country Report – France 2022–2025, Annex 3 (Publications Office of the European " +
  "Union, 2026). © European Union, 2026, CC BY 4.0. Reproduced from the report; we did not " +
  "run EUROMOD.";

test("the full credit links its licence and its report", () => {
  const markup = renderToStaticMarkup(
    createElement(SourceCredit, {
      text: CREDIT,
      reportUrl: "https://example.test/jrc/Y16_CR_FR.pdf",
    }),
  );
  expect(markup).toContain('href="https://creativecommons.org/licenses/by/4.0/"');
  expect(markup).toContain(">CC BY 4.0</a>");
  expect(markup).toContain('href="https://example.test/jrc/Y16_CR_FR.pdf"');
  expect(markup).toContain(">EUROMOD Country Report – France 2022–2025</a>");
  expect(markup).toContain("JRC and the French EUROMOD national team");
});

test("without a report address only the licence is linked", () => {
  const markup = renderToStaticMarkup(createElement(SourceCredit, { text: CREDIT }));
  expect(markup.match(/<a /g)).toHaveLength(1);
  expect(markup).toContain('href="https://creativecommons.org/licenses/by/4.0/"');
});
