import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import pptxgen from "pptxgenjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const source = path.join(root, "content/features/slides.json");
const outPath =
  process.argv[2] ?? path.join(root, "public/downloads/studybuddy_feature_deck.pptx");

const { slides } = JSON.parse(readFileSync(source, "utf8"));

const PALETTE = {
  cream: "FBF9F3",
  green: "3D5E2E",
  teal: "2A7F78",
  amber: "C07A1E",
  ink: "1F2A1A",
  rule: "E5E1D5",
  white: "FFFFFF",
  footer: "6B7280",
  kickerOnGreen: "F2C27B",
};
const FONT = "Calibri";
const hex = (c) => c.replace("#", "").toUpperCase();

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE";
pres.title = "StudyBuddy OnDemand feature guide";

function cover(slide, s) {
  slide.background = { color: PALETTE.green };
  slide.addShape(pres.shapes.OVAL, {
    x: 9.2,
    y: -1.4,
    w: 6.2,
    h: 6.2,
    fill: { color: PALETTE.teal },
    line: { type: "none" },
  });
  slide.addShape(pres.shapes.OVAL, {
    x: 10.9,
    y: 4.6,
    w: 4.4,
    h: 4.4,
    fill: { color: PALETTE.amber },
    line: { type: "none" },
  });
  slide.addText(s.kicker.toUpperCase(), {
    x: 0.8,
    y: 1.9,
    w: 8,
    h: 0.4,
    fontFace: FONT,
    fontSize: 13,
    bold: true,
    color: PALETTE.kickerOnGreen,
    charSpacing: 1.5,
  });
  slide.addText(s.title, {
    x: 0.8,
    y: 2.4,
    w: 8.2,
    h: 2.0,
    fontFace: FONT,
    fontSize: 50,
    bold: true,
    color: PALETTE.white,
    valign: "top",
  });
  slide.addText(
    s.points.map((p, i) => ({
      text: p,
      options: { breakLine: i < s.points.length - 1 },
    })),
    {
      x: 0.8,
      y: 4.6,
      w: 7.6,
      h: 1.4,
      fontFace: FONT,
      fontSize: 18,
      color: PALETTE.white,
      valign: "top",
      paraSpaceAfter: 6,
    },
  );
}

function closing(slide, s, index) {
  slide.background = { color: PALETTE.amber };
  slide.addShape(pres.shapes.OVAL, {
    x: -2.2,
    y: 4.2,
    w: 6.4,
    h: 6.4,
    fill: { color: PALETTE.green },
    line: { type: "none" },
  });
  slide.addText(s.kicker.toUpperCase(), {
    x: 0.8,
    y: 1.3,
    w: 11,
    h: 0.4,
    fontFace: FONT,
    fontSize: 13,
    bold: true,
    color: PALETTE.white,
    charSpacing: 1.5,
  });
  slide.addText(s.title, {
    x: 0.8,
    y: 1.8,
    w: 11.5,
    h: 1.2,
    fontFace: FONT,
    fontSize: 40,
    bold: true,
    color: PALETTE.white,
    valign: "top",
  });
  slide.addText(
    s.points.map((p, i) => ({
      text: p,
      options: { breakLine: i < s.points.length - 1 },
    })),
    {
      x: 0.8,
      y: 3.2,
      w: 9.5,
      h: 1.6,
      fontFace: FONT,
      fontSize: 22,
      color: PALETTE.white,
      valign: "top",
      paraSpaceAfter: 8,
    },
  );
  slide.addText(String(index + 1), {
    x: 12.2,
    y: 6.85,
    w: 0.6,
    h: 0.3,
    fontFace: FONT,
    fontSize: 10,
    color: PALETTE.white,
    align: "right",
  });
}

function content(slide, s, index) {
  slide.background = { color: PALETTE.cream };
  slide.addShape(pres.shapes.RECTANGLE, {
    x: 0,
    y: 0,
    w: 0.18,
    h: 7.5,
    fill: { color: hex(s.accent) },
    line: { type: "none" },
  });
  slide.addText(s.kicker.toUpperCase(), {
    x: 0.8,
    y: 0.5,
    w: 11.5,
    h: 0.35,
    fontFace: FONT,
    fontSize: 12,
    bold: true,
    color: hex(s.kickerColor),
    charSpacing: 1.5,
  });
  slide.addText(s.title, {
    x: 0.8,
    y: 0.85,
    w: 11.8,
    h: 1.2,
    fontFace: FONT,
    fontSize: 28,
    bold: true,
    color: PALETTE.green,
    valign: "top",
  });

  const cardY = 2.3;
  const cardH = Math.min(4.6, 1.0 + s.points.length * 0.9);
  slide.addShape(pres.shapes.ROUNDED_RECTANGLE, {
    x: 0.8,
    y: cardY,
    w: 11.7,
    h: cardH,
    rectRadius: 0.12,
    fill: { color: PALETTE.white },
    line: { color: PALETTE.rule, width: 0.75 },
  });
  slide.addText(
    s.points.map((p) => ({
      text: p,
      options: { bullet: { indent: 18 }, breakLine: true },
    })),
    {
      x: 1.2,
      y: cardY + 0.35,
      w: 11.0,
      h: cardH - 0.6,
      fontFace: FONT,
      fontSize: 22,
      color: PALETTE.ink,
      valign: "top",
      paraSpaceAfter: 12,
    },
  );
  slide.addText(String(index + 1), {
    x: 12.2,
    y: 6.85,
    w: 0.6,
    h: 0.3,
    fontFace: FONT,
    fontSize: 10,
    color: PALETTE.footer,
    align: "right",
  });
}

slides.forEach((s, i) => {
  const slide = pres.addSlide();
  if (i === 0) cover(slide, s);
  else if (i === slides.length - 1) closing(slide, s, i);
  else content(slide, s, i);
});

await pres.writeFile({ fileName: outPath });
console.log(`wrote ${outPath} (${slides.length} slides)`);
