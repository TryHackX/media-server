/** A tab's history for `npm test`: entries with their addresses, moved through as a browser does — go() answers later, with `popstate`. */
export class FakeTab extends EventTarget {
  entries = [{ state: null, url: new URL("https://example.test/") }];
  at = 0;
  scrollY = 0;
  setTimeout = setTimeout;
  clearTimeout = clearTimeout;

  history = {
    tab: this,
    get state() { return this.tab.entries[this.tab.at].state; },
    pushState(state, _title, url) {
      const { tab } = this;
      const address = new URL(url ?? tab.location.href, tab.location.href);
      tab.entries = [...tab.entries.slice(0, tab.at + 1), { state: structuredClone(state), url: address }];
      tab.at += 1;
    },
    replaceState(state, _title, url) {
      const { tab } = this;
      tab.entries[tab.at] = { state: structuredClone(state), url: new URL(url ?? tab.location.href, tab.location.href) };
    },
    go(delta) { setTimeout(() => this.tab.travel(delta)); }
  };

  get location() { return this.entries[this.at].url; }

  /** The visitor presses Back or Forward (`delta` entries at once from the list a long press opens). */
  travel(delta) {
    const target = this.at + delta;
    if (target < 0 || target >= this.entries.length) return;
    this.at = target;
    this.dispatchEvent(Object.assign(new Event("popstate"), { state: this.history.state }));
  }
}
