// Injected into every chatgpt.com page before its own scripts run.
// Wraps window.fetch: for POSTs whose URL matches window.__localaiStreamPattern, it reads a
// clone of the response body and forwards each chunk to Python via window.__localaiCapture.
// The page still gets the original, untouched Response.
(() => {
  if (window.__localaiHooked) return;
  window.__localaiHooked = true;

  const pattern = new RegExp(window.__localaiStreamPattern);
  const pageKey = Math.random().toString(36).slice(2);
  const originalFetch = window.fetch;
  let seq = 0;

  const send = (event) => {
    try {
      if (typeof window.__localaiCapture === "function") window.__localaiCapture(event);
    } catch (_) {}
  };

  window.fetch = async function (...args) {
    const response = await originalFetch.apply(this, args);
    try {
      const input = args[0];
      const init = args[1] || {};
      const url = typeof input === "string" ? input : (input && input.url) || String(input);
      const method = (init.method || (input && input.method) || "GET").toUpperCase();
      if (method === "POST" && pattern.test(url) && response.body) {
        const id = `${pageKey}:${++seq}`;
        const reader = response.clone().body.getReader();
        const decoder = new TextDecoder();
        send({
          kind: "start",
          id,
          url,
          status: response.status,
          contentType: response.headers.get("content-type") || "",
        });
        (async () => {
          try {
            for (;;) {
              const { done, value } = await reader.read();
              if (done) break;
              send({ kind: "chunk", id, data: decoder.decode(value, { stream: true }) });
            }
            send({ kind: "end", id });
          } catch (err) {
            send({ kind: "error", id, data: String(err) });
          }
        })();
      }
    } catch (_) {}
    return response;
  };
})();
