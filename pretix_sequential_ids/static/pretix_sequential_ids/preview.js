document.addEventListener("DOMContentLoaded", function () {
    "use strict";
    var out = document.getElementById("seqid-preview");
    if (!out) return;

    function field(name) {
        return document.querySelector("[data-seqid-preview=" + name + "]");
    }

    function render(text) {
        var year = out.getAttribute("data-year");
        return text
            .replace(/\{year\}/g, year)
            .replace(/\{yy\}/g, year.slice(-2))
            .replace(/\{month\}/g, out.getAttribute("data-month"));
    }

    function update() {
        var pad = parseInt(field("zero_pad").value, 10) || 0;
        var start = parseInt(field("start_from").value, 10);
        if (isNaN(start) || start < 0) start = 1;
        var examples = [start, start + 1, start + 2].map(function (n) {
            var s = String(n);
            while (s.length < pad) s = "0" + s;
            return render(field("prefix").value) + s + render(field("suffix").value);
        });
        out.textContent = examples.join(", ") + ", …";
    }

    ["prefix", "suffix", "zero_pad", "start_from"].forEach(function (name) {
        var el = field(name);
        if (el) el.addEventListener("input", update);
    });
    update();
});
