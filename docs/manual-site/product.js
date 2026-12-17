// Keep bookmarks to the former long landing page usable.
const gallerySections = new Set([
  'workflow', 'research', 'pacs', 'viewing', 'cpr', 'fusion', 'analysis', 'documents',
  'ai', 'lesion-ai', 'quality', 'appearance', 'controls',
]);
function restoreGalleryLink() {
  if (gallerySections.has(location.hash.slice(1))) {
    location.replace('features.html' + location.hash);
  }
}
window.addEventListener('hashchange', restoreGalleryLink);
restoreGalleryLink();

// Keep the direct MP4 link usable without JavaScript or native dialog support.
const demo = document.querySelector('#product-demo');
if (typeof demo?.showModal === 'function') {
  const link = document.querySelector('.play-demo');
  const video = demo.querySelector('video');
  const fallback = demo.querySelector('[download]');
  link.addEventListener('click', event => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    fallback.hidden = true;
    demo.showModal();
    video.src = link.href;
    // Native controls remain available if the browser requires another gesture.
    video.play().catch(() => {});
  });
  video.addEventListener('error', () => { fallback.hidden = false; });
  demo.addEventListener('click', event => {
    if (event.target === demo) demo.close();
  });
  demo.addEventListener('close', () => {
    video.pause();
    video.removeAttribute('src');
    video.load();
    link.focus({preventScroll: true});
  });
  window.addEventListener('pagehide', () => demo.close());
}
