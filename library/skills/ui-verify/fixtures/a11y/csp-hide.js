const root = document.getElementById('host').attachShadow({ mode: 'open' });
const link = document.createElement('link');
link.rel = 'stylesheet';
link.href = 'csp-shadow.css';
const p = document.createElement('p');
p.id = 'shadow-text';
p.textContent = 'Text inside an open shadow root';
root.append(link, p);
