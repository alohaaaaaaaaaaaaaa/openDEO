// Only the native windows inject this, even when sharing a server with a browser.
// Leave overflow and input handling intact for scrolling and keyboard navigation.
if (window === window.top) {
  document.addEventListener(
    "DOMContentLoaded",
    () => {
      const style = document.createElement("style");
      style.textContent = `
      * { scrollbar-width: none !important; }
      ::-webkit-scrollbar { display: none; width: 0; height: 0; }
    `;
      document.head.append(style);
    },
    { once: true },
  );
}
