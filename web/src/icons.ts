const SVG = "http://www.w3.org/2000/svg";

type Shape = [tag: "path" | "rect" | "circle", attrs: Record<string, string>];

const path = (d: string): Shape => ["path", { d }];
const dot = (cx: string): Shape => ["circle", { cx, cy: "12", r: "1.2" }];
const MIC: Shape[] = [
  ["rect", { x: "9", y: "3.5", width: "6", height: "11", rx: "3" }],
  path("M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v2.5"),
];

const ICONS = {
  history: [path("M4 6h16M4 12h16M4 18h10")],
  bell: [
    path("M6 8a6 6 0 0 1 12 0c0 7 3 8 3 8H3s3-1 3-8"),
    path("M10.3 20a1.9 1.9 0 0 0 3.4 0"),
  ],
  mic: MIC,
  micOff: [...MIC, path("M4 4l16 16")],
  power: [path("M12 3.5v8"), path("M7 6.5a7 7 0 1 0 10 0")],
  more: [dot("6"), dot("12"), dot("18")],
  chevronDown: [path("m6 9 6 6 6-6")],
  chevronUp: [path("m6 15 6-6 6 6")],
  chevronRight: [path("m9 6 6 6-6 6")],
  check: [path("m5 12 5 5 9-10")],
  close: [path("M6 6l12 12M18 6 6 18")],
  expand: [path("M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7")],
  bolt: [path("M13 3 5 13.5h6L10 21l8-10.5h-6z")],
  wifiOff: [
    path(
      "M2 8.5a15 15 0 0 1 20 0M5.5 12a10 10 0 0 1 13 0M9 15.5a5 5 0 0 1 6 0",
    ),
    path("M3 3l18 18"),
  ],
  device: [
    ["rect", { x: "7", y: "3", width: "10", height: "18", rx: "2.5" }],
    path("M11 18h2"),
  ],
  chip: [
    ["rect", { x: "4", y: "4", width: "16", height: "16", rx: "3" }],
    path("M9 9h6v6H9z"),
  ],
  pulse: [path("M3 12h4l2-6 4 12 2-6h6")],
  doc: [path("M6 3h9l4 4v14H6z"), path("M9 11h7M9 15h7")],
  speaker: [path("M4 10v4h4l5 4V6L8 10z"), path("M16 9a4 4 0 0 1 0 6")],
} satisfies Record<string, Shape[]>;

export type IconName = keyof typeof ICONS;

export function icon(
  name: IconName,
  size: number,
  strokeWidth: number,
): SVGSVGElement {
  const svg = document.createElementNS(SVG, "svg");
  for (const [key, value] of Object.entries({
    width: String(size),
    height: String(size),
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": String(strokeWidth),
    "aria-hidden": "true",
  })) {
    svg.setAttribute(key, value);
  }
  for (const [tag, attrs] of ICONS[name]) {
    const shape = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attrs)) {
      shape.setAttribute(key, value);
    }
    svg.append(shape);
  }
  return svg;
}
