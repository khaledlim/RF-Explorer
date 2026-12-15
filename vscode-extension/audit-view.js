'use strict';

const { createInventory } = require('./inventory-view');
const { createDom } = require('./webview-dom');
const { createTools } = require('./tools-view');

// Lucide (ISC) outlines, the same icon family as the RF Explorer web app.
const ICONS = {
    repo: '<path d="M9 20H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H20a2 2 0 0 1 2 2v5"/><circle cx="13" cy="12" r="2"/><path d="M18 19c-2.8 0-5-2.2-5-5v8"/><circle cx="20" cy="19" r="2"/>',
    graph: '<rect x="16" y="16" width="6" height="6" rx="1"/><rect x="2" y="16" width="6" height="6" rx="1"/><rect x="9" y="2" width="6" height="6" rx="1"/><path d="M5 16v-3a1 1 0 0 1 1-1h12a1 1 0 0 1 1 1v3"/><path d="M12 12V8"/>',
    findings: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="M12 8v4"/><path d="M12 16h.01"/>',
    suite: '<path d="M4 22h14a2 2 0 0 0 2-2V7l-5-5H6a2 2 0 0 0-2 2v4"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="m5 12-3 3 3 3"/><path d="m9 18 3-3-3-3"/>',
    resource: '<path d="M11 21.73a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73z"/><path d="M12 22V12"/><path d="m3.3 7 7.703 4.734a2 2 0 0 0 1.994 0L20.7 7"/><path d="m7.5 4.27 9 5.15"/>',
    library: '<path d="m16 6 4 14"/><path d="M12 6v14"/><path d="M8 8v12"/><path d="M4 4v16"/>',
    test: '<path d="M14 2v6a2 2 0 0 0 .245.96l5.51 10.08A2 2 0 0 1 18 22H6a2 2 0 0 1-1.755-2.96l5.51-10.08A2 2 0 0 0 10 8V2"/><path d="M6.453 15h11.094"/><path d="M8.5 2h7"/>',
    keyword: '<rect width="8" height="8" x="3" y="3" rx="2"/><path d="M7 11v4a2 2 0 0 0 2 2h4"/><rect width="8" height="8" x="13" y="13" rx="2"/>',
    technical: '<path d="M15.39 4.39a1 1 0 0 0 1.68-.474 2.5 2.5 0 1 1 3.014 3.015 1 1 0 0 0-.474 1.68l1.683 1.682a2.414 2.414 0 0 1 0 3.414L19.61 15.39a1 1 0 0 1-1.68-.474 2.5 2.5 0 1 0-3.014 3.015 1 1 0 0 1 .474 1.68l-1.683 1.682a2.414 2.414 0 0 1-3.414 0L8.61 19.61a1 1 0 0 0-1.68.474 2.5 2.5 0 1 1-3.014-3.015 1 1 0 0 0 .474-1.68l-1.683-1.682a2.414 2.414 0 0 1 0-3.414L4.39 8.61a1 1 0 0 1 1.68.474 2.5 2.5 0 1 0 3.014-3.015 1 1 0 0 1-.474-1.68l1.683-1.682a2.414 2.414 0 0 1 3.414 0z"/>',
    variable: '<path d="M8 21s-4-3-4-9 4-9 4-9"/><path d="M16 3s4 3 4 9-4 9-4 9"/><line x1="15" x2="9" y1="9" y2="15"/><line x1="9" x2="15" y1="9" y2="15"/>',
    tag: '<path d="M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z"/><circle cx="7.5" cy="7.5" r=".5" fill="currentColor"/>',
    calls: '<polyline points="15 10 20 15 15 20"/><path d="M4 4v7a4 4 0 0 0 4 4h12"/>',
    code: '<polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/>',
    chevron: '<path d="m9 18 6-6-6-6"/>',
    search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    wrench: '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
    format: '<path d="M15 12H3"/><path d="M17 18H3"/><path d="M21 6H3"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>',
    close: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    copy: '<rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
    searchCode: '<path d="m13 13.5 2-2.5-2-2.5"/><path d="m21 21-4.3-4.3"/><path d="M9 8.5 7 11l2 2.5"/><circle cx="11" cy="11" r="8"/>',
    environment: '<path d="M12 17v4"/><path d="m15.2 4.9-.9-.4"/><path d="m15.2 7.1-.9.4"/><path d="m16.9 3.2-.4-.9"/><path d="m16.9 8.8-.4.9"/><path d="m19.5 2.3-.4.9"/><path d="m19.5 9.7-.4-.9"/><path d="m21.7 4.5-.9.4"/><path d="m21.7 7.5-.9-.4"/><path d="M22 13v2a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h7"/><path d="M8 21h8"/><circle cx="18" cy="6" r="3"/>',
    server: '<rect width="20" height="8" x="2" y="2" rx="2" ry="2"/><rect width="20" height="8" x="2" y="14" rx="2" ry="2"/><line x1="6" x2="6.01" y1="6" y2="6"/><line x1="6" x2="6.01" y1="18" y2="18"/>',
    monitor: '<rect width="20" height="14" x="2" y="3" rx="2"/><line x1="8" x2="16" y1="21" y2="21"/><line x1="12" x2="12" y1="17" y2="21"/>',
    sbom: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
    refresh: '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
    folder: '<path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2"/>',
    alert: '<circle cx="12" cy="12" r="10"/><line x1="12" x2="12" y1="8" y2="12"/><line x1="12" x2="12.01" y1="16" y2="16"/>',
    book: '<path d="M12 7v14"/><path d="M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z"/>',
    external: '<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    sheet: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M8 13h2"/><path d="M14 13h2"/><path d="M8 17h2"/><path d="M14 17h2"/>',
    json: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M10 12a1 1 0 0 0-1 1v1a1 1 0 0 1-1 1 1 1 0 0 1 1 1v1a1 1 0 0 0 1 1"/><path d="M14 18a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1 1 1 0 0 1-1-1v-1a1 1 0 0 0-1-1"/>',
    play: '<polygon points="6 3 20 12 6 21 6 3"/>',
};

function auditView(theme = 'dark') {
    const mode = theme === 'light' ? 'light' : 'dark';
    const icon = name => `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name]}</svg>`;
    const brand = `<span class="brand-mark"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true">
    <path d="M19.07 4.93A10 10 0 0 0 6.99 3.34M4 6h.01M2.29 9.62A10 10 0 1 0 21.31 8.35M16.24 7.76A6 6 0 1 0 8.23 16.67M12 18h.01M17.99 11.66A6 6 0 0 1 15.77 16.67m-2.36-6.08 5.66-5.66"/>
    <circle cx="12" cy="12" r="2"/></svg></span>`;
    return `<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; form-action 'none'">
    <style>
    *{box-sizing:border-box}body{margin:0}
    header{border-bottom:1px solid var(--border)}
    nav{display:flex}
    button,select,input{font:inherit}button{cursor:pointer}
    nav button{background:none;color:inherit;border:0;border-bottom:2px solid transparent}
    nav button,h2,.group h3{display:flex;gap:8px;align-items:center}
    h2{margin:0;font-size:18px}.toolbar{display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap}
    .action{display:inline-flex;gap:6px;align-items:center;border:1px solid transparent;border-radius:4px}
    .action:hover{background:var(--vscode-button-secondaryHoverBackground)}
    .action:disabled{opacity:.6;cursor:default}
    .actions{display:flex;gap:8px;flex-wrap:wrap}
    .graph-status{color:var(--muted)}
    .viewport{overflow:auto;max-height:70vh}
    #diagram{position:relative}#diagram svg{position:absolute;inset:0;pointer-events:none}
    .edge{fill:none;stroke:var(--vscode-descriptionForeground);stroke-width:1.5}.edge.cycle{stroke:var(--vscode-editorError-foreground);stroke-dasharray:6 4}
    .node{position:absolute;width:216px;height:46px;text-align:left;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding:5px 9px;border:1px solid var(--border);border-left:3px solid var(--kind,var(--accent));background:var(--vscode-editor-background,#111a2b);color:inherit}
    .node:hover{background:var(--vscode-list-hoverBackground)}
    .node small{display:block;margin-top:3px;overflow:hidden;text-overflow:ellipsis}
    .group{border:1px solid var(--border);min-width:0}
    .group h3 .count{margin-left:auto;color:var(--muted)}
    #inventory-body{display:grid;gap:14px;margin-top:4px}
    .filters{display:flex;gap:10px;flex-wrap:wrap;margin:14px 0}
    input,select{padding:6px 8px;border:1px solid var(--vscode-input-border,var(--border));background:var(--vscode-input-background,var(--surface));color:var(--vscode-input-foreground,inherit)}
    #search{flex:1;min-width:160px}small,#status{color:var(--vscode-descriptionForeground)}
    #findings{display:grid;gap:5px}.finding{text-align:left;padding:9px 12px;border:1px solid var(--vscode-panel-border);background:var(--vscode-editor-background);color:inherit}
    .finding:hover{background:var(--vscode-list-hoverBackground)}.finding small{display:block;margin-top:4px}.finding strong{margin-right:8px}
    .severity-E{color:var(--vscode-editorError-foreground)}.severity-W{color:var(--vscode-editorWarning-foreground)}.severity-I{color:var(--vscode-editorInfo-foreground)}
    body{--border:var(--vscode-panel-border,#465653);--surface:var(--vscode-sideBar-background,#1b2925);--muted:var(--vscode-descriptionForeground,#b6c6bd);--brand:#176c54;--brand-hover:#10503e;--accent:#70d4ac;--graph-blue:#88b6ff}
    body[data-theme=dark]{color-scheme:dark;--vscode-editor-background:#16221f;--vscode-editor-foreground:#e0eae7;--vscode-sideBar-background:#202f2b;--vscode-panel-border:#364944;--vscode-descriptionForeground:#a9bcb7;--vscode-focusBorder:#51acaa;--vscode-textLink-foreground:#70d4ac;--vscode-list-hoverBackground:#2a3d38;--vscode-input-background:#1b2a26;--vscode-input-foreground:#e0eae7;--vscode-input-border:#3f544e;--vscode-button-secondaryBackground:#2d423c;--vscode-button-secondaryForeground:#e0eae7;--vscode-button-secondaryHoverBackground:#37504a;--vscode-editorWidget-background:#202f2b;--vscode-editorWidget-border:#3f544e;--vscode-toolbar-hoverBackground:#2f453f;--vscode-editorError-foreground:#f48771;--vscode-editorWarning-foreground:#e7bd6b;--vscode-editorInfo-foreground:#6cb6ff;--vscode-charts-blue:#81a8ff;--vscode-charts-green:#58d5af;--vscode-charts-orange:#f0a35e;--vscode-charts-purple:#bd9dfa;--vscode-charts-yellow:#e6c86e;--accent:#70d4ac;--graph-blue:#88b6ff}
    body[data-theme=light]{color-scheme:light;--vscode-editor-background:#f4f7f6;--vscode-editor-foreground:#202a2b;--vscode-sideBar-background:#ffffff;--vscode-panel-border:#dce4e2;--vscode-descriptionForeground:#5f6f6d;--vscode-focusBorder:#087a88;--vscode-textLink-foreground:#176c54;--vscode-list-hoverBackground:#edf2f0;--vscode-input-background:#ffffff;--vscode-input-foreground:#202a2b;--vscode-input-border:#ccd8d4;--vscode-button-secondaryBackground:#e4efea;--vscode-button-secondaryForeground:#155a45;--vscode-button-secondaryHoverBackground:#d6e7df;--vscode-editorWidget-background:#ffffff;--vscode-editorWidget-border:#ccd8d4;--vscode-toolbar-hoverBackground:#e2ece8;--vscode-editorError-foreground:#b13939;--vscode-editorWarning-foreground:#946200;--vscode-editorInfo-foreground:#0a6fb4;--vscode-charts-blue:#255eac;--vscode-charts-green:#176c54;--vscode-charts-orange:#b25a00;--vscode-charts-purple:#6f42c1;--vscode-charts-yellow:#8a6d00;--accent:#176c54;--graph-blue:#255eac}
    #theme-toggle{position:absolute;top:18px;right:clamp(14px,4vw,40px);display:inline-grid;place-items:center;width:40px;height:40px;padding:0;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--vscode-editor-foreground)}
    #theme-toggle:hover{background:var(--vscode-list-hoverBackground);color:var(--accent)}
    #theme-toggle .icon{width:22px;height:22px}#theme-toggle .theme-sun,body[data-theme=dark] #theme-toggle .theme-moon{display:none}
    body[data-theme=dark] #theme-toggle .theme-sun{display:block}body[data-theme=dark] #theme-toggle{border-color:var(--vscode-focusBorder)}
    body{background:var(--vscode-editor-background,#15201d);color:var(--vscode-editor-foreground,#edf5f0);font:var(--vscode-font-size,13px) var(--vscode-font-family,system-ui)}
    header{position:relative;padding:22px clamp(14px,4vw,40px) 0;border-color:var(--border);background:linear-gradient(120deg,color-mix(in srgb,var(--accent) 10%,var(--surface)),var(--surface) 65%)}
    .brand{display:flex;gap:14px;align-items:center;margin-bottom:19px}
    .brand-mark{display:grid;place-items:center;width:48px;height:48px;flex:none;border-radius:10px;background:var(--brand);color:#fff}
    .brand-mark svg{width:32px;height:32px}
    .eyebrow{margin:0 0 4px;color:var(--accent);font-size:10px;font-weight:700;letter-spacing:.16em;text-transform:uppercase}
    h1{margin:0;font-size:24px;line-height:1.12;letter-spacing:-.025em}
    .subtitle,.section-copy{margin:5px 0 0;color:var(--muted);line-height:1.5}
    nav{display:inline-flex;gap:2px;flex-wrap:wrap;padding:3px;border:1px solid var(--border);border-radius:11px;background:color-mix(in srgb,var(--vscode-editor-foreground,#fff) 6%,transparent);margin-bottom:16px}
    nav button{padding:7px 14px;border-radius:8px;border:0;background:none;color:var(--muted);font-weight:500;transition:background .15s,color .15s,box-shadow .15s}
    nav button:hover{color:var(--vscode-editor-foreground,#fff);background:color-mix(in srgb,var(--vscode-editor-foreground,#fff) 7%,transparent)}
    nav button[aria-pressed=true]{background:var(--vscode-editor-background,#15201d);color:var(--graph-blue);font-weight:600;box-shadow:0 1px 3px #0006,0 0 0 1px color-mix(in srgb,var(--graph-blue) 42%,transparent)}
    .icon{width:16px;height:16px;flex:none}
    main{padding:22px clamp(14px,4vw,40px)}
    button:focus-visible,input:focus-visible,select:focus-visible,.viewport:focus-visible{outline:2px solid var(--vscode-focusBorder,var(--accent));outline-offset:2px}
    .action{padding:7px 11px;background:var(--vscode-button-secondaryBackground,#263653);color:var(--vscode-button-secondaryForeground,inherit)}
    .primary{background:var(--brand);color:#fff}
    .primary:hover{background:var(--brand-hover)}
    .graph-meta{display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin:14px 0 8px}
    .graph-status{margin:0}.legend{display:flex;gap:8px 14px;flex-wrap:wrap;color:var(--muted)}
    .legend span{display:inline-flex;gap:6px;align-items:center}.legend .icon{width:14px;height:14px;color:var(--kind)}
    body{--k-execution:#e0584d;--k-suite:#4f8df7;--k-test:#4f8df7;--k-resource:#2ecc71;--k-user:#22c3d6;--k-library:#b5304f;--k-technical:#b98150;--k-unresolved:#ffd43b}
    body[data-theme=light]{--k-execution:#b13939;--k-suite:#1f6fd6;--k-test:#1f6fd6;--k-resource:#14873f;--k-user:#0b7f93;--k-library:#8b1e3f;--k-technical:#8a5a2b;--k-unresolved:#b58900}
    .execution{--kind:var(--k-execution)}
    .exec-stats{display:flex;gap:6px;align-items:center;flex-wrap:wrap;padding:10px 12px}
    .pill.exec-pass{color:var(--k-resource);background:color-mix(in srgb,var(--k-resource) 15%,transparent)}
    .pill.exec-fail{color:var(--k-execution);background:color-mix(in srgb,var(--k-execution) 15%,transparent)}
    .pill.exec-skip{color:var(--muted)}
    .suite{--kind:var(--k-suite)}.test{--kind:var(--k-test)}.resource{--kind:var(--k-resource)}.user{--kind:var(--k-user)}
    .library{--kind:var(--k-library)}.technical{--kind:var(--k-technical)}.unresolved{--kind:var(--k-unresolved)}
    .canvas{position:relative;border:1px solid color-mix(in srgb,var(--graph-blue) 34%,var(--border));border-radius:10px;background:color-mix(in srgb,var(--graph-blue) 7%,var(--surface))}
    .viewport{border:0;border-radius:inherit;min-height:240px;background-image:radial-gradient(color-mix(in srgb,var(--graph-blue) 30%,transparent) 1px,transparent 1px);background-size:18px 18px}
    .edge:not(.cycle){stroke:color-mix(in srgb,var(--graph-blue) 55%,var(--muted));opacity:.75;transition:stroke .15s,opacity .15s}
    .edge.active{stroke:var(--graph-blue)!important;stroke-width:2.6;opacity:1}
    [hidden]{display:none!important}
    .zoom-tools{display:flex;gap:4px;margin:10px;justify-content:flex-end}
    .zoom-tools button{min-width:33px;padding:4px 7px}
    .node{display:block;border-radius:9px;cursor:default;box-shadow:0 2px 7px #0002;border-left-width:4px;border-color:color-mix(in srgb,var(--kind,var(--accent)) 40%,var(--border));background:color-mix(in srgb,var(--kind,var(--accent)) 13%,var(--vscode-editor-background));font:inherit;font-weight:600;transition:box-shadow .15s,opacity .15s,background .15s}
    .node.opens{cursor:pointer}
    .node.unresolved{border-style:dashed;border-left-style:solid}
    .node:hover{border-color:var(--kind,var(--accent));background:color-mix(in srgb,var(--kind,var(--accent)) 22%,var(--vscode-editor-background));box-shadow:0 6px 16px #0003}
    .node:focus-visible{outline:2px solid var(--vscode-focusBorder,var(--accent));outline-offset:2px}
    .node.active{box-shadow:0 6px 16px color-mix(in srgb,var(--graph-blue) 40%,transparent)}
    .node.pinned{box-shadow:0 0 0 2px var(--graph-blue),0 6px 16px color-mix(in srgb,var(--graph-blue) 40%,transparent)}
    #diagram.focus .node:not(.active){opacity:.25}
    #diagram.focus .edge:not(.active),#diagram.focus .edge-label:not(.active){opacity:.1}
    .edge-hit{fill:none;stroke:transparent;stroke-width:14;pointer-events:stroke;cursor:default}
    .edge-label{pointer-events:all}.edge-label rect{fill:transparent;stroke:none}
    .edge-label text{fill:var(--muted);font-size:11px;font-weight:700;paint-order:stroke;stroke:color-mix(in srgb,var(--graph-blue) 7%,var(--surface));stroke-width:4px;stroke-linejoin:round}
    .edge-label.active text{fill:var(--graph-blue)}
    .header-row{display:flex;gap:6px 16px;align-items:flex-start;justify-content:space-between;flex-wrap:wrap}
    .interpreter-slot{margin:3px 0 16px auto}
    .split-detail>.group{margin-top:12px}
    .split-detail>.toolbar{margin:18px 0 14px}
    .heading-actions{margin-left:auto;display:flex;gap:6px}.heading-actions .action{padding:3px 9px;font-size:12px;font-weight:500}.heading-actions .ico .icon,.heading-actions .icon{width:14px;height:14px}
    .foldable>summary{display:flex;gap:10px;align-items:center;padding:10px 12px;cursor:pointer;list-style:none;border-top:2px solid var(--kind,var(--accent));border-radius:8px 8px 0 0}
    .foldable>summary::-webkit-details-marker{display:none}.foldable>summary:hover{background:var(--vscode-list-hoverBackground)}
    .foldable[open]>summary{border-bottom:1px solid var(--border)}
    .foldable:not([open])>summary{border-radius:8px}
    .fold-title{font-size:15px}.foldable>summary .count{margin-left:auto;min-width:26px;padding:2px 6px;border-radius:12px;text-align:center;color:var(--muted);background:color-mix(in srgb,var(--kind) 15%,transparent)}
    .node-flags{position:absolute;bottom:5px;right:6px;display:flex;gap:4px}.node.flagged{padding-right:62px}
    .node-flag{padding:0 7px;border-radius:999px;font-size:10px;font-weight:700;line-height:16px;text-transform:none}
    .flag-orphan{background:color-mix(in srgb,#f59e0b 24%,transparent);color:#f5c06b}.flag-cycle{background:color-mix(in srgb,#ef4444 22%,transparent);color:#f48771}
    body[data-theme=light] .flag-orphan{color:#92400e;background:#fef3c7}body[data-theme=light] .flag-cycle{color:#b13939;background:#fde2e2}
    .edge.unused{stroke:var(--k-unresolved)!important;stroke-dasharray:3 4}
    .clearable{position:relative;display:flex;flex:1 1 auto;min-width:0;align-items:center}
    .clearable>input{width:100%;padding-right:30px}
    .clear-button{position:absolute;right:5px;display:inline-grid;place-items:center;width:22px;height:22px;padding:0;border:0;border-radius:50%;background:none;color:var(--muted)}
    .clear-button:hover{background:var(--vscode-toolbar-hoverBackground);color:var(--vscode-editor-foreground)}
    .clear-button .icon{width:14px;height:14px}
    .pill.has-tip{cursor:help}
    .interpreter-bar select{min-width:220px;max-width:min(420px,100%)}
    .interpreter-bar{display:flex;gap:6px;align-items:center;flex-wrap:wrap;max-width:100%}
    .interpreter-label{display:flex;gap:8px;align-items:center;color:var(--muted);font-weight:600}
    .interpreter-bar .ico{color:var(--muted)}
    .interpreter-status{color:var(--muted);font-size:12px}.interpreter-status.error{color:var(--vscode-editorError-foreground)}
    .node small{color:var(--muted);text-transform:capitalize;font-size:10px}
    .group{padding:0;background:var(--surface);border-color:var(--border);border-radius:9px}
    .group h3{margin:0;padding:12px;border-bottom:1px solid var(--border);border-top:2px solid var(--kind,var(--accent));border-radius:8px 8px 0 0}
    .kind-icon{display:grid;place-items:center;width:28px;height:28px;border-radius:8px;color:var(--kind,var(--accent));background:color-mix(in srgb,var(--kind,var(--accent)) 16%,transparent);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--kind,var(--accent)) 30%,transparent)}
    .group h3 .count{min-width:26px;padding:2px 6px;border-radius:12px;text-align:center;background:color-mix(in srgb,var(--kind) 15%,transparent)}
    .group-body{padding:5px}.group-body.doc{padding:10px 14px}
    .empty{color:var(--muted);padding:10px;margin:0}
    .variable{--kind:var(--vscode-charts-orange,#f0a35e)}.tag{--kind:var(--vscode-charts-yellow,#e6c86e)}
    .search{display:flex;gap:8px;align-items:center;min-width:min(100%,280px);padding:0 9px;border:1px solid var(--vscode-input-border,var(--border));border-radius:5px;background:var(--vscode-input-background)}
    .search input{flex:1;border:0;background:none;padding:7px 0;outline:0}.search:focus-within{outline:2px solid var(--vscode-focusBorder,var(--accent))}
    .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:16px 0}
    .kpi{display:flex;gap:10px;align-items:center;padding:10px 12px;border:1px solid var(--border);border-top:2px solid var(--kind,var(--accent));border-radius:10px;background:var(--surface);color:inherit;text-align:left}
    .kpi:hover{background:var(--vscode-list-hoverBackground)}
    .kpi[aria-pressed=true]{background:color-mix(in srgb,var(--kind) 11%,var(--surface));box-shadow:0 0 0 1px var(--kind)}
    .kpi-text{display:grid;gap:3px}.kpi-value{font-size:20px;font-weight:650;line-height:1}.kpi-label{color:var(--muted);font-size:11px}
    .item{border-top:1px solid var(--border)}.group-body>.item:first-child,.group-body>.row:first-child{border-top:0}
    .item>summary{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:8px 10px;cursor:pointer;list-style:none;border-radius:6px}
    .item>summary::-webkit-details-marker{display:none}.item>summary:hover{background:var(--vscode-list-hoverBackground)}
    .item .item{border-top:0}
    .chevron{display:inline-grid;color:var(--muted);transition:transform .15s}details[open]>summary .chevron{transform:rotate(90deg)}
    .sub{margin:0 0 6px 22px;padding-left:12px;border-left:1px solid var(--border)}
    .ico{display:inline-grid;color:var(--kind,var(--muted))}
    .row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:9px 10px;border-top:1px solid var(--border)}
    .link{padding:0;border:0;background:none;color:var(--vscode-textLink-foreground,var(--accent));text-align:left}
    .link:hover{text-decoration:underline}.name{font-weight:600}.link.chip{font-size:11px}
    .path{color:var(--muted);font-size:11px;overflow-wrap:anywhere}.value{font-family:var(--vscode-editor-font-family,monospace)}
    .chips{display:inline-flex;gap:6px;flex-wrap:wrap;align-items:center;margin-left:auto}
    .pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;white-space:nowrap;color:var(--muted);background:color-mix(in srgb,var(--muted) 16%,transparent)}
    .pill.kind-user{color:var(--vscode-charts-green,#58d5af);background:color-mix(in srgb,var(--vscode-charts-green,#58d5af) 15%,transparent)}
    .pill.kind-technical{color:var(--vscode-charts-purple,#bd9dfa);background:color-mix(in srgb,var(--vscode-charts-purple,#bd9dfa) 15%,transparent)}
    .pill.kind-unresolved{color:var(--vscode-editorWarning-foreground,#e7bd6b);background:color-mix(in srgb,var(--vscode-editorWarning-foreground,#e7bd6b) 15%,transparent)}
    .pill.kind-tag{color:var(--vscode-charts-yellow,#e6c86e);background:color-mix(in srgb,var(--vscode-charts-yellow,#e6c86e) 14%,transparent)}
    .calls{list-style:none;padding-top:0;padding-bottom:0}.call{display:flex;gap:8px;align-items:center;padding:4px 0}
    .call.user{--kind:var(--vscode-charts-green,#58d5af)}.call.technical{--kind:var(--vscode-charts-purple,#bd9dfa)}.call.unresolved{--kind:var(--vscode-editorWarning-foreground,#e7bd6b)}
    .show-more{margin:8px 10px}
    .package-dialog{width:min(680px,94vw);max-height:84vh;padding:0;border:1px solid var(--border);border-radius:12px;background:var(--surface);color:var(--vscode-editor-foreground);box-shadow:0 20px 60px #0009}
    .package-dialog::backdrop{background:#000a}
    .dialog-head{display:flex;gap:10px;align-items:center;padding:14px 16px;border-bottom:1px solid var(--border)}
    .dialog-head h2{margin:0;font-size:18px;overflow-wrap:anywhere}.dialog-head .icon-button{margin-left:auto}
    .dialog-body{padding:14px 16px;overflow:auto;max-height:calc(84vh - 66px)}.dialog-body .actions{justify-content:flex-end}
    .package-summary{margin:4px 0 14px;line-height:1.55}
    .package-meta{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:8px 18px;margin:0 0 14px}
    .package-meta dt{color:var(--muted)}.package-meta dd{margin:0;overflow-wrap:anywhere}
    .package-section{margin-top:12px}.package-section h3{margin:0 0 6px;font-size:14px}.package-section summary{cursor:pointer;font-weight:600}
    .package-list{margin:6px 0 0;padding-left:20px;overflow-wrap:anywhere;line-height:1.6}
    .ext-link{color:var(--vscode-textLink-foreground,var(--accent))}
    #groups{grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));gap:14px}
    input,select{border-radius:5px;padding:7px 9px;max-width:100%}
    .finding{border-color:var(--border);border-radius:6px;padding:10px 12px}
    .finding strong{display:inline-block;border:1px solid currentColor;border-radius:4px;padding:1px 5px;font-size:11px}
    .spin svg{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
    @media (prefers-reduced-motion:reduce){.spin svg{animation:none}}
    .notice{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:12px 0;padding:10px 12px;border:1px solid var(--border);border-radius:8px;background:color-mix(in srgb,var(--graph-blue) 10%,transparent)}
    .notice span:not(.ico){flex:1;min-width:180px}
    .notice.error{border-color:var(--vscode-editorError-foreground,#f48771);background:color-mix(in srgb,var(--vscode-editorError-foreground,#f48771) 10%,transparent)}
    .inline{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:14px 0}
    .inline>input{flex:1;min-width:200px;border-radius:5px}.check{display:flex;gap:6px;align-items:center}
    .kpi.static:hover{background:var(--surface)}.kpi.static{cursor:default}
    .label{min-width:130px}
    .combo{position:relative;max-width:560px;margin:14px 0}.combo .search{min-width:0}
    .combo-list{position:absolute;z-index:20;left:0;right:0;top:calc(100% + 4px);max-height:min(380px,55vh);overflow:auto;padding:4px;border:1px solid var(--vscode-editorWidget-border,var(--border));border-radius:8px;background:var(--vscode-editorWidget-background,var(--surface));box-shadow:0 8px 24px #0007}
    .combo-list[hidden]{display:none}.combo-list .empty{padding:8px 10px}
    .library-item{display:flex;gap:8px;align-items:center;padding:7px 9px;border-radius:6px;cursor:pointer}
    .library-item:hover,.library-item[aria-selected=true]{background:var(--vscode-list-hoverBackground)}
    .library-item[aria-selected=true]{box-shadow:inset 2px 0 var(--vscode-charts-purple,#bd9dfa)}
    .library-item .name{flex:1;font-weight:500;overflow-wrap:anywhere}.library-item .ico{color:var(--vscode-charts-purple,#bd9dfa)}
    .split-detail{min-width:0}
    .doc{line-height:1.55;overflow-wrap:anywhere}.doc table{border-collapse:collapse;margin:8px 0}
    .doc th,.doc td{border:1px solid var(--border);padding:4px 8px;text-align:left}
    .doc pre,.doc code{font-family:var(--vscode-editor-font-family,monospace);background:color-mix(in srgb,var(--muted) 14%,transparent);border-radius:4px}
    .doc code{padding:1px 4px}.doc pre{padding:8px;overflow:auto}.doc a{color:var(--vscode-textLink-foreground,var(--accent))}
    .keyword-doc .sub{padding-bottom:8px}.keyword-doc .doc{margin-bottom:8px}
    .keyword-doc>summary{flex-wrap:nowrap}.keyword-doc .name{flex:none;max-width:55%;overflow-wrap:anywhere}
    .keyword-doc .pill{flex:none}
    .args{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--muted);font:12px var(--vscode-editor-font-family,monospace)}
    .icon-button{display:inline-grid;place-items:center;flex:none;width:22px;height:22px;padding:0;border:0;border-radius:5px;background:none;color:var(--muted)}
    .icon-button.bordered{width:32px;height:32px;border:1px solid var(--border);background:var(--surface);color:var(--vscode-editor-foreground)}
    .action[aria-pressed=true]{color:var(--graph-blue);box-shadow:inset 0 0 0 1px var(--graph-blue)}
    .icon-button:hover{background:var(--vscode-toolbar-hoverBackground,var(--vscode-list-hoverBackground));color:var(--accent)}
    .signature{margin:0 0 10px;padding:8px 10px 8px 26px;border-left:2px solid var(--accent);border-radius:4px;background:color-mix(in srgb,var(--muted) 10%,transparent);font:12px/1.6 var(--vscode-editor-font-family,monospace);overflow-wrap:anywhere}
    .group-body>.search{margin:6px 6px 8px}.group-body>.action{margin:8px 10px}
    @media (forced-colors:active){.legend .icon,.kind-icon{color:CanvasText}.edge:not(.cycle){stroke:CanvasText}}
    </style></head><body data-theme="${mode}">
    <header><button id="theme-toggle" type="button">${icon('moon').replace('class="icon"', 'class="icon theme-moon"')}${icon('sun').replace('class="icon"', 'class="icon theme-sun"')}</button>
    <div class="brand">${brand}<div><h1>RF Explorer</h1>
    <p class="subtitle">Workspace audit &amp; dependency explorer</p></div></div><div class="header-row"><nav aria-label="Audit views">
    <button id="inventory-tab" type="button" aria-pressed="true">${icon('repo')}Inventory</button>
    <button id="graph-tab" type="button" aria-pressed="false">${icon('graph')}Graph</button>
    <button id="live-tab" type="button" aria-pressed="false">${icon('findings')}Robocop findings</button>
    <button id="environment-tab" type="button" aria-pressed="false">${icon('environment')}Environment</button>
    <button id="libraries-tab" type="button" aria-pressed="false">${icon('library')}Libraries</button>
    <button id="keywords-tab" type="button" aria-pressed="false">${icon('searchCode')}Keyword search</button>
    <button id="sbom-tab" type="button" aria-pressed="false">${icon('sbom')}SBOM</button></nav>
    <div id="interpreter-slot" class="interpreter-slot"></div></div></header>
    <main>
    <section id="live" hidden><div class="toolbar"><div><h2>Robocop findings</h2><p id="status" role="status" class="section-copy">Run an audit to view Robocop findings.</p></div>
    <div class="actions"><button id="robocop-format" class="action" type="button" disabled title="Format Robot files with Robocop (robocop format)">${icon('format')}Format</button>
    <button id="robocop-fix" class="action primary" type="button" disabled title="Apply Robocop's safe automatic fixes (robocop check --fix)">${icon('wrench')}Auto-fix</button></div></div>
    <p class="section-copy">Format and Auto-fix change files on disk. Review the result in Source Control, then fix the remaining findings manually.</p>
    <div class="filters"><input id="search" type="search" aria-label="Filter findings" placeholder="Filter by file, rule or message">
    <select id="severity" aria-label="Severity"><option value="">All severities</option><option value="E">Error</option><option value="W">Warning</option><option value="I">Information</option></select></div>
    <div id="findings"></div></section>
    <section id="graph" hidden>
    <div class="toolbar"><div><h2 id="graph-title">Repository Architecture</h2><p class="section-copy">Click: focus dependencies · Double-click: open file</p></div><div class="actions">
    <button id="architecture" class="action" type="button" aria-pressed="true" title="Show the repository architecture">Repository</button>
    <button id="pick-file-graph" class="action primary" type="button" disabled title="Pick a Robot file to graph">File Graph</button>
    <button id="refresh-graph" class="icon-button bordered" type="button" title="Refresh the graph" aria-label="Refresh the graph">${icon('refresh')}</button></div></div>
    <div id="graph-scan" class="notice" role="status" hidden><span class="ico spin">${icon('refresh')}</span><span id="graph-scan-text"></span></div>
    <div class="graph-meta"><p id="graph-status" class="graph-status" role="status"></p><div id="legend" class="legend" hidden>
    <span class="suite">${icon('suite')}Suite / Test</span><span class="resource">${icon('resource')}Resource</span><span class="user">${icon('keyword')}User keyword</span><span class="library">${icon('library')}Library</span><span class="technical">${icon('technical')}Standard / 3rd party</span><span class="unresolved">${icon('findings')}Unresolved</span></div></div>
    <div id="canvas" class="canvas" hidden><div id="viewport" class="viewport" tabindex="0" aria-label="Dependency graph">
    <div id="diagram"></div></div>
    <div class="zoom-tools" aria-label="Graph zoom"><button id="zoom-out" class="action" type="button" aria-label="Zoom out">−</button>
    <button id="zoom-reset" class="action" type="button" title="Reset zoom">100%</button>
    <button id="zoom-in" class="action" type="button" aria-label="Zoom in">+</button></div></div></section>
    <section id="inventory"><div class="toolbar"><div><h2>Workspace Inventory</h2>
    <p class="section-copy">Libraries, resources, tests, keywords and their calls. Select a name to open it in the editor.</p></div>
    <label class="search">${icon('search')}<input id="inventory-search" type="search" aria-label="Filter inventory" placeholder="Filter by name, path or call"></label></div>
    <div id="inventory-body"><p class="empty">Run an audit to explore the workspace.</p></div></section>
    <section id="environment" hidden><div id="environment-body"></div></section>
    <section id="libraries" hidden><div id="libraries-body"></div></section>
    <section id="keywords" hidden><div id="keywords-body"></div></section>
    <section id="sbom" hidden><div id="sbom-body"></div></section></main>
    <script>
    (() => {
      const vscode = acquireVsCodeApi();
      const ICONS = ${JSON.stringify(ICONS)};
      ${createDom.toString()}
      const dom = createDom(ICONS);
      const { get } = dom;
      let findings = [];
      let findingsVersion;
      let graphVersion;
      let inventoryData;
      let zoom = 100;
      ${createInventory.toString()}
      const inventoryView = createInventory(vscode, dom, () => graphVersion);
      ${createTools.toString()}
      const tools = createTools(vscode, dom, () => graphVersion, () => (inventoryData && inventoryData.keywords) || []);
      const names = {E:'Error', W:'Warning', I:'Information'};
      function render() {
        const version = findingsVersion;
        const query = get('search').value.trim().toLowerCase(), severity = get('severity').value;
        const rows = [];
        findings.forEach((item, index) => {
          if (severity && item.severity !== severity) return;
          if (!([item.file,item.rule,item.message].join(' ').toLowerCase().includes(query))) return;
          const row = document.createElement('button'); row.type = 'button'; row.className = 'finding';
          const badge = document.createElement('strong'); badge.className = 'severity-' + item.severity;
          badge.textContent = names[item.severity];
          const location = document.createElement('small');
          location.textContent = item.file + ':' + item.line + ':' + item.column + (item.rule ? '  /  ' + item.rule : '');
          row.append(badge, document.createTextNode(item.message), location);
          row.addEventListener('click', () => vscode.postMessage({type:'openFinding', index, version}));
          rows.push(row);
        });
        if (!rows.length && (query || severity)) {
          const empty = document.createElement('p'); empty.className = 'empty';
          empty.textContent = 'No findings match these filters.'; rows.push(empty);
        }
        get('findings').replaceChildren(...rows);
      }
      get('search').addEventListener('input', render);
      get('severity').addEventListener('change', render);
      const tabs = ['inventory', 'graph', 'live', 'environment', 'libraries', 'keywords', 'sbom'];
      function selectTab(tab) {
        for (const other of tabs) {
          get(other).hidden = other !== tab;
          get(other+'-tab').setAttribute('aria-pressed', String(other === tab));
        }
        tools.activate(tab);
      }
      for (const tab of tabs) get(tab+'-tab').addEventListener('click', () => selectTab(tab));
      get('architecture').addEventListener('click', () => vscode.postMessage({type:'architecture'}));
      get('refresh-graph').addEventListener('click', () => vscode.postMessage({type:'refreshGraph'}));
      get('pick-file-graph').addEventListener('click', () => vscode.postMessage({type:'pickFileGraph'}));
      function setZoom(value) {
        zoom = Math.min(160, Math.max(50, value));
        get('diagram').style.zoom = zoom + '%';
        get('zoom-reset').textContent = zoom + '%';
        get('zoom-out').disabled = zoom === 50;
        get('zoom-in').disabled = zoom === 160;
      }
      get('zoom-in').addEventListener('click', () => setZoom(zoom + 10));
      get('zoom-out').addEventListener('click', () => setZoom(zoom - 10));
      get('zoom-reset').addEventListener('click', () => setZoom(100));
      let resetFocus = () => {};
      get('viewport').addEventListener('click', event => { if (!event.target.closest('.node')) resetFocus(); });
      function renderGraph(graph, version, perFile) {
        const diagram = get('diagram');
        diagram.replaceChildren();
        get('canvas').hidden = get('legend').hidden = !graph?.nodes.length;
        if (!graph?.nodes.length) return;
        const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
        const columns = new Map(), positions = new Map(), nodeById = new Map(), edgeItems = [], placed = [];
        let w = 0, h = 0, pinned = null;
        const elements = graph.nodes.map((node,index) => {
          const level = node.level ?? 0, row = columns.get(level) ?? 0;
          columns.set(level,row+1);
          const x = 18 + level * 290, y = 18 + row * 60;
          positions.set(node.id, {x,y});
          w = Math.max(w,x+270); h = Math.max(h,y+64);
          const opensFile = node.path || node.site || (perFile && node.defined);
          const item = document.createElement('div'); item.className = 'node';
          if (node.kind) item.classList.add(node.kind);
          item.classList.toggle('opens', Boolean(opensFile));
          item.style.left = x+'px'; item.style.top = y+'px';
          item.textContent = node.label; item.title = node.title || node.path || node.label;
          const detail = document.createElement('small'); detail.textContent = node.kind;
          // Like the web report: a resource nobody imports is tagged, and so are files caught in an import cycle.
          // The tags sit in the corner of the node.
          const FLAGS = { orphan: 'Orphan', cycle: 'Cycle' };
          const flags = document.createElement('span'); flags.className = 'node-flags';
          for (const flag of node.flags || []) {
            if (!FLAGS[flag]) continue;
            const badge = document.createElement('span');
            badge.className = 'node-flag flag-' + flag; badge.textContent = FLAGS[flag];
            flags.append(badge);
          }
          if ((node.flags || []).includes('orphan')) {
            item.title += String.fromCharCode(10) + 'Potentially orphaned resource: no in-repository imports found. Confirm whether it is still needed.';
          }
          item.append(detail);
          if (flags.childElementCount) { item.classList.add('flagged'); item.append(flags); }
          item.tabIndex = 0; item.setAttribute('role', 'button'); item.dataset.id = node.id;
          item.addEventListener('mouseenter', () => { if (!pinned) focusNode(node.id); });
          item.addEventListener('mouseleave', () => { if (!pinned) clearFocus(); });
          item.addEventListener('click', () => {
            const same = pinned === node.id;
            clearFocus(); pinned = same ? null : node.id;
            if (pinned) { item.classList.add('pinned'); focusNode(node.id); }
          });
          if (opensFile) {
            const open = () => vscode.postMessage({type:'openNode', index, version});
            item.addEventListener('dblclick', open);
            item.addEventListener('keydown', event => { if (event.key === 'Enter') open(); });
          }
          nodeById.set(node.id, item);
          return item;
        });
        for (const edge of graph.edges) {
          const a = positions.get(edge.from), b = positions.get(edge.to);
          if (!a || !b) continue;
          const start = a.x+216, forward = b.x > a.x;
          const end = b.x+(forward ? 0 : 216), y1 = a.y+23, y2 = b.y+(a === b ? 38 : 23);
          const control = forward ? ' '+(end-35) : ' '+(Math.max(start,end)+42);
          const line = document.createElementNS(svg.namespaceURI,'path');
          line.setAttribute('class', edge.flag === 'cycle' ? 'edge cycle' : edge.flag === 'unused' ? 'edge unused' : 'edge');
          line.setAttribute('d', 'M'+start+' '+y1+' C'+(start+42)+' '+y1+control+' '+y2+' '+end+' '+y2+
            ' m'+(forward ? -6 : 6)+' -4 l'+(forward ? 6 : -6)+' 4 l'+(forward ? -6 : 6)+' 4');
          svg.append(line);
          const hit = document.createElementNS(svg.namespaceURI,'path');
          hit.setAttribute('class', 'edge-hit');
          hit.setAttribute('d', 'M'+start+' '+y1+' C'+(start+42)+' '+y1+control+' '+y2+' '+end+' '+y2);
          svg.append(hit);
          let label = null;
          if (edge.count > 1) {
            let labelX, labelY = (y1+y2)/2;
            const text = '\u00d7' + edge.count, width = 10 + 7*text.length;
            const free = (x, y) => !placed.some(other => Math.abs(other.x-x) < width+2 && Math.abs(other.y-y) < 20);
            if (forward) {
              // Labels sit in the gap between two columns, never over a node, on the curve itself.
              const from = Math.round((a.x-18)/290), to = Math.round((b.x-18)/290);
              const gap = 271 + 290 * (from + Math.floor((to-from-1)/2));
              const pointAt = target => {
                let low = 0, high = 1;
                for (let step = 0; step < 24; step++) {
                  const mid = (low+high)/2, v = 1-mid;
                  const x = v*v*v*start + 3*v*v*mid*(start+42) + 3*v*mid*mid*(end-35) + mid*mid*mid*end;
                  if (x < target) low = mid; else high = mid;
                }
                const v = 1-low;
                return { x: v*v*v*start + 3*v*v*low*(start+42) + 3*v*low*low*(end-35) + low*low*low*end,
                  y: v*v*v*y1 + 3*v*v*low*y1 + 3*v*low*low*y2 + low*low*low*y2 };
              };
              // Slide along the curve inside the gap until the label clears the ones already placed.
              const spot = [0, 16, -16, 30, -30].map(shift => pointAt(gap+shift)).find(point => free(point.x, point.y)) || pointAt(gap);
              labelX = spot.x; labelY = spot.y;
            } else {
              labelX = Math.max(start,end)+30;
            }
            placed.push({ x: labelX, y: labelY });
            label = document.createElementNS(svg.namespaceURI,'g');
            label.setAttribute('class', 'edge-label');
            const caption = document.createElementNS(svg.namespaceURI,'text');
            caption.setAttribute('x', labelX); caption.setAttribute('y', labelY+4); caption.setAttribute('text-anchor', 'middle');
            caption.textContent = text;
            const target = document.createElementNS(svg.namespaceURI,'rect');
            for (const [name, value] of [['x', labelX-width/2], ['y', labelY-10], ['width', width], ['height', 20]]) target.setAttribute(name, value);
            label.append(target, caption);
            svg.append(label);
          }
          const item = {edge, line, label};
          edgeItems.push(item);
          // Pointing at a link (or its count) highlights it and the two files or keywords it joins.
          for (const part of [hit, label]) {
            if (!part) continue;
            part.addEventListener('mouseenter', () => { if (!pinned) focusEdge(item); });
            part.addEventListener('mouseleave', () => { if (!pinned) clearFocus(); });
          }
        }
        function focusEdge({ edge, line, label }) {
          diagram.classList.add('focus');
          line.classList.add('active'); label?.classList.add('active');
          nodeById.get(edge.from)?.classList.add('active'); nodeById.get(edge.to)?.classList.add('active');
        }
        function clearFocus() {
          diagram.classList.remove('focus');
          for (const item of nodeById.values()) item.classList.remove('active', 'pinned');
          for (const { line, label } of edgeItems) { line.classList.remove('active'); label?.classList.remove('active'); }
        }
        function focusNode(id) {
          diagram.classList.add('focus');
          // Everything the node depends on and everything that depends on it, not the links between the two sides.
          const reach = (source, target) => {
            const seen = new Set([id]), pending = [id];
            while (pending.length) {
              const current = pending.pop();
              for (const { edge } of edgeItems) {
                if (edge[source] !== current || seen.has(edge[target])) continue;
                seen.add(edge[target]); pending.push(edge[target]);
              }
            }
            return seen;
          };
          const down = reach('from', 'to'), up = reach('to', 'from');
          nodeById.get(id)?.classList.add('active');
          for (const { edge, line, label } of edgeItems) {
            const linked = (down.has(edge.from) && down.has(edge.to)) || (up.has(edge.from) && up.has(edge.to));
            if (!linked) continue;
            line.classList.add('active'); label?.classList.add('active');
            nodeById.get(edge.from)?.classList.add('active'); nodeById.get(edge.to)?.classList.add('active');
          }
        }
        resetFocus = () => { clearFocus(); pinned = null; };
        svg.setAttribute('width',w); svg.setAttribute('height',h);
        diagram.style.width = w+'px'; diagram.style.height = h+'px';
        diagram.append(svg,...elements);
      }
      window.addEventListener('message', event => {
        if (event.data?.type === 'inspect') {
          tools.receive(event.data);
          return;
        }
        if (event.data?.type === 'findings') {
          findings = event.data.items;
          findingsVersion = event.data.version;
          get('status').textContent = event.data.status || 'Run an audit to view Robocop findings.';
          for (const action of ['format', 'fix']) get('robocop-' + action).disabled = !event.data.canFix || event.data.busy;
          render();
        }
        if (event.data?.type === 'graph') {
          const { graph, inventory: items, status, title, version, select, canPickFile, loading } = event.data;
          // A scan can take a while: say so where the results will appear, in place of the plain status text.
          get('graph-scan').hidden = !loading;
          get('graph-scan-text').textContent = status || '';
          if (graphVersion !== version) setZoom(100);
          graphVersion = version;
          inventoryData = items;
          get('graph-title').textContent = title;
          get('graph-status').textContent = loading ? '' : status;
          get('pick-file-graph').disabled = !canPickFile;
          get('architecture').setAttribute('aria-pressed', String(title === 'Repository Architecture'));
          renderGraph(graph,version,title !== 'Repository Architecture');
          inventoryView.set(items, status, loading);
          if (tabs.includes(select)) selectTab(select);
        }
      });
      for (const action of ['format', 'fix']) {
        get('robocop-' + action).addEventListener('click', () => vscode.postMessage({type:'robocop', action}));
      }
      const themeToggle = get('theme-toggle');
      function applyTheme(mode) {
        document.body.dataset.theme = mode;
        themeToggle.title = mode === 'dark' ? 'Switch to light mode' : 'Switch to dark mode';
        themeToggle.setAttribute('aria-label', themeToggle.title);
      }
      themeToggle.addEventListener('click', () => {
        const mode = document.body.dataset.theme === 'dark' ? 'light' : 'dark';
        applyTheme(mode);
        vscode.postMessage({type:'theme', value: mode});
      });
      applyTheme(document.body.dataset.theme);
      vscode.postMessage({type:'ready'});
      // Scan the Python environment as soon as the panel opens; Libraries reuses the result.
      tools.activate('environment');
    })();
    </script></body></html>`;
}

module.exports = { auditView };
