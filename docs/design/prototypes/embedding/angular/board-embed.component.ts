// PROTOTYPE (docs/design/embedding.md): a yamlboard report or dashboard in an Angular application.
import { Component, ElementRef, HostListener, Input, OnChanges, ViewChild, inject } from "@angular/core"
import { DomSanitizer, SafeResourceUrl } from "@angular/platform-browser"

@Component({
  selector: "board-embed",
  template: `<iframe #frame [src]="src" title="Board" allow="clipboard-write"
                     style="width: 100%; height: 100%; border: 0"></iframe>`,
})
export class BoardEmbedComponent implements OnChanges {
  @Input({ required: true }) board = "" // the board's origin, a constant of the application
  @Input({ required: true }) path = "" // "/?report=Regional%20sales" or "/dashboard?dashboard=Regional"
  @ViewChild("frame", { static: true }) frame!: ElementRef<HTMLIFrameElement>
  src?: SafeResourceUrl
  private sanitizer = inject(DomSanitizer)

  ngOnChanges(): void {
    const url = new URL(this.path, this.board)
    if (url.origin !== this.board) throw new Error("not a page of the board")
    url.searchParams.set("embed", "true") // no token here: an address is logged and copied
    this.src = this.sanitizer.bypassSecurityTrustResourceUrl(url.href)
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
    if (!answer.ok) return board?.postMessage({ type: "yamlboard:end" }, this.board) // signed out of the host
    const { token } = await answer.json()
    board?.postMessage({ type: "yamlboard:token", nonce, token }, this.board)
  }
}
