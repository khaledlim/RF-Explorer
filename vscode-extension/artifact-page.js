'use strict';

// Runs inside the webview (serialized with toString); it must not use closures from this module.
function viewer() {
    const data = JSON.parse(document.getElementById('data').textContent);
    const frame = document.getElementById('frame');
    const buttons = { report: document.getElementById('show-report'), log: document.getElementById('show-log') };
    // Robot's report and log find each other through logURL / reportURL; they are rewired to this viewer.
    const withSetting = (html, key, url) => html.replace(new RegExp('"' + key + '":"[^"]*"'), () => '"' + key + '":' + JSON.stringify(url));
    const bridge = hash => '<script>(function(){var hash=' + JSON.stringify(hash) + ';if(hash&&!location.hash)location.hash=hash;' +
        'document.addEventListener("click",function(event){var link=event.target.closest&&event.target.closest("a[href]");' +
        'var match=link&&link.getAttribute("href").match(/^rf-artifact:(log|report)(#.*)?$/);if(!match)return;' +
        'event.preventDefault();parent.postMessage({rfArtifact:match[1],hash:match[2]||""},"*");},true);})();<\/script>';

    function show(kind, hash) {
        if (typeof data[kind] !== 'string') return;
        let html = withSetting(data[kind], 'logURL', typeof data.log === 'string' ? 'rf-artifact:log' : '');
        html = withSetting(html, 'reportURL', typeof data.report === 'string' ? 'rf-artifact:report' : '');
        html = /<head[^>]*>/i.test(html) ? html.replace(/<head[^>]*>/i, head => head + bridge(hash)) : bridge(hash) + html;
        for (const name of ['report', 'log']) {
            buttons[name].hidden = typeof data[name] !== 'string';
            buttons[name].setAttribute('aria-pressed', String(name === kind));
        }
        document.getElementById('title').textContent = data.titles[kind];
        frame.srcdoc = html;
    }

    for (const name of ['report', 'log']) buttons[name].addEventListener('click', () => show(name, ''));
    window.addEventListener('message', event => {
        const message = event.data;
        if (event.source !== frame.contentWindow || !message) return;
        if ((message.rfArtifact === 'log' || message.rfArtifact === 'report') && typeof message.hash === 'string') {
            show(message.rfArtifact, message.hash.slice(0, 500));
        }
    });
    show(data.current, '');
}

// Page showing a Robot Framework log or report; the document runs in a sandboxed frame without access to VS Code.
function artifactPage({ current, report, log, titles }) {
    const json = JSON.stringify({ current, report, log, titles })
        .replace(/</g, '\\u003c').replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029');
    return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Robot Framework results</title>
<style>
html,body{height:100%;margin:0}
body{display:flex;flex-direction:column;background:var(--vscode-editor-background);color:var(--vscode-editor-foreground);font:13px var(--vscode-font-family,sans-serif)}
.bar{display:flex;gap:8px;align-items:center;padding:8px 12px;border-bottom:1px solid var(--vscode-panel-border,#8884)}
#title{margin-right:auto;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
button{padding:5px 14px;border:1px solid var(--vscode-button-border,#8886);border-radius:6px;background:var(--vscode-button-secondaryBackground);color:var(--vscode-button-secondaryForeground);font:inherit;font-weight:600;cursor:pointer}
button[aria-pressed=true]{background:var(--vscode-button-background);color:var(--vscode-button-foreground)}
button[hidden]{display:none}
iframe{flex:1;width:100%;border:0;background:#fff}
</style></head><body>
<div class="bar"><span id="title"></span><button id="show-report" type="button" aria-pressed="false">Report</button><button id="show-log" type="button" aria-pressed="false">Log</button></div>
<iframe id="frame" title="Robot Framework results" sandbox="allow-scripts allow-modals allow-downloads"></iframe>
<script type="application/json" id="data">${json}</script>
<script>(${viewer.toString()})();</script>
</body></html>`;
}

module.exports = { artifactPage };
