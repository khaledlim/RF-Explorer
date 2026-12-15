'use strict';

// Runs inside the webview (serialized with toString); it must not use closures from this module.
function createDom(ICONS) {
    const get = id => document.getElementById(id);
    const el = (tag, className, text) => {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    };
    const iconEl = (name, className) => {
        const node = el('span', className || 'ico');
        node.innerHTML = '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ' +
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + ICONS[name] + '</svg>';
        return node;
    };
    const pill = (text, className) => el('span', 'pill' + (className ? ' ' + className : ''), text);
    const fileName = value => String(value).split(String.fromCharCode(92)).join('/').split('/').pop();
    const button = (label, onClick, options = {}) => {
        const node = el('button', 'action' + (options.primary ? ' primary' : ''));
        node.type = 'button';
        if (options.icon) node.append(iconEl(options.icon));
        node.append(label);
        if (options.title) node.title = options.title;
        node.addEventListener('click', onClick);
        return node;
    };
    return { get, el, iconEl, pill, fileName, button };
}

module.exports = { createDom };
