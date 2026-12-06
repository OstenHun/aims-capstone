import wire from "./wire.json";
import { parseEvent } from "../lib/protocol";

export const id = "run-web-test";
export const normal = wire.answered;
export const abstained = wire.abstained;
export const frame = (event: unknown) => {
  const e = event as { seq: number; type: string };
  return { id: String(e.seq), event: e.type, data: JSON.stringify(event) };
};
export const encode = (event: unknown) => {
  const f = frame(event);
  return `id: ${f.id}\nevent: ${f.event}\ndata: ${f.data}\n\n`;
};
export const parsed = () => normal.map(e => parseEvent(frame(e), id));
export const control = (type: string, seq: number, payload = {}) => ({ ...normal[0], type, seq, payload });
