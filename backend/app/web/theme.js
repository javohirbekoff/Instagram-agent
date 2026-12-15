// Apply the saved light/dark choice before first paint (default: dark).
try { var t = localStorage.getItem("theme"); if (t) document.documentElement.dataset.theme = t; } catch (e) { /* storage unavailable */ }
