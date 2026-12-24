import "@angular/compiler"
import { Component } from "@angular/core"
import { bootstrapApplication } from "@angular/platform-browser"
import { BoardEmbedComponent } from "./board-embed.component"

declare const BOARD: string // set by the page (host.py)

@Component({
  selector: "app-root",
  imports: [BoardEmbedComponent],
  template: `
    <h1>Orders portal (Angular)</h1>
    <nav>
      <button (click)="path = '/?report=Regional%20sales'">Report</button>
      <button (click)="path = '/?report=Margins'">Margins</button>
      <button (click)="path = '/dashboard?dashboard=Regional'">Dashboard</button>
    </nav>
    <board-embed [board]="board" [path]="path" style="display: block; height: 720px"></board-embed>`,
})
class AppComponent {
  board = BOARD
  path = "/?report=Regional%20sales"
}

bootstrapApplication(AppComponent)
