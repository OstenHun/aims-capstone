export interface SseMessage {
  event: string;
  data: string;
  id?: string;
  retry?: number;
}

export class SseParser {
  private buffer = "";
  private eventName = "message";
  private dataLines: string[] = [];
  private eventId: string | undefined;
  private retry: number | undefined;

  constructor(private readonly onMessage: (message: SseMessage) => void) {}

  feed(chunk: string) {
    this.buffer += chunk;
    this.scan(false);
  }

  finish() {
    this.scan(true);
    this.dispatch();
  }

  private scan(final: boolean) {
    let cursor = 0;

    while (cursor < this.buffer.length) {
      let lineEnd = -1;
      let delimiterLength = 0;

      for (let index = cursor; index < this.buffer.length; index += 1) {
        const char = this.buffer[index];
        if (char === "\n") {
          lineEnd = index;
          delimiterLength = 1;
          break;
        }
        if (char === "\r") {
          if (index === this.buffer.length - 1 && !final) {
            break;
          }
          lineEnd = index;
          delimiterLength = this.buffer[index + 1] === "\n" ? 2 : 1;
          break;
        }
      }

      if (lineEnd < 0) {
        break;
      }

      this.processLine(this.buffer.slice(cursor, lineEnd));
      cursor = lineEnd + delimiterLength;
    }

    this.buffer = this.buffer.slice(cursor);

    if (final && this.buffer.length > 0) {
      const finalLine = this.buffer.endsWith("\r")
        ? this.buffer.slice(0, -1)
        : this.buffer;
      this.buffer = "";
      this.processLine(finalLine);
    }
  }

  private processLine(line: string) {
    if (line === "") {
      this.dispatch();
      return;
    }
    if (line.startsWith(":")) {
      return;
    }

    const colon = line.indexOf(":");
    const field = colon < 0 ? line : line.slice(0, colon);
    let value = colon < 0 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) {
      value = value.slice(1);
    }

    switch (field) {
      case "event":
        this.eventName = value || "message";
        break;
      case "data":
        this.dataLines.push(value);
        break;
      case "id":
        if (!value.includes("\0")) {
          this.eventId = value;
        }
        break;
      case "retry": {
        const retry = Number(value);
        if (Number.isInteger(retry) && retry >= 0) {
          this.retry = retry;
        }
        break;
      }
      default:
        break;
    }
  }

  private dispatch() {
    if (this.dataLines.length > 0) {
      this.onMessage({
        event: this.eventName,
        data: this.dataLines.join("\n"),
        ...(this.eventId !== undefined ? { id: this.eventId } : {}),
        ...(this.retry !== undefined ? { retry: this.retry } : {}),
      });
    }

    this.eventName = "message";
    this.dataLines = [];
    this.retry = undefined;
  }
}
