// A yamlboard report or dashboard in an Angular application (docs/how-to/embed.md): copy it into yours.
import { Component, ElementRef, HostListener, Input, OnChanges, ViewChild, inject } from "@angular/core"
import { DomSanitizer, SafeResourceUrl } from "@angular/platform-browser"

@Component({
  selector: "board-embed",
  template: `<iframe #frame [src]="src" title="Report" style="width: 100%; height: 100%; border: 0"></iframe>`,
})
export class BoardEmbedComponent implements OnChanges {
  @Input({ required: true }) board = "" // the board's origin, a constant of the application: https://reports.example.com
  @Input() report?: string // a report's id, or
  @Input() dashboard?: string // a dashboard's name
  @ViewChild("frame", { static: true }) frame!: ElementRef<HTMLIFrameElement>
  src?: SafeResourceUrl
  private sanitizer = inject(DomSanitizer)

  ngOnChanges(): void {
    const url = new URL(this.report ? "embed" : "embed-dashboard", this.board)
    if (this.report) url.searchParams.set("report", this.report)
    else url.searchParams.set("dashboard", this.dashboard ?? "")
    this.src = this.sanitizer.bypassSecurityTrustResourceUrl(url.href) // no token here: an address is logged and copied
  }

  @HostListener("window:message", ["$event"])
  async onMessage(e: MessageEvent): Promise<void> {
    const board = this.frame.nativeElement.contentWindow
    if (e.origin !== this.board || e.source !== board || e.data?.type !== "yamlboard:token-request") return
    const nonce = e.data.nonce
    const answer = await fetch("/api/board-token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ nonce }),
    })
    if (!answer.ok) return board?.postMessage({ type: "yamlboard:end" }, this.board) // signed out of the application
    const { token } = await answer.json()
    board?.postMessage({ type: "yamlboard:token", nonce, token }, this.board)
  }
}
