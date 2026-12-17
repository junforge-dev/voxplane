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

// Each choice remains a full-resolution link without JavaScript. Fetch only a
// requested view and keep the previous image visible while its replacement loads.
const preview = document.querySelector('.preview-image');
if (preview && HTMLImageElement.prototype.decode) {
  const choices = [...document.querySelectorAll('.preview-choices [data-scene]')];
  let selected = choices[0];
  let pending;
  async function showPreview(choice) {
    if (choice === selected) {
      pending = null;
      preview.removeAttribute('aria-busy');
      return;
    }
    const next = new Image();
    pending = next;
    preview.setAttribute('aria-busy', 'true');
    next.alt = choice.dataset.description;
    next.sizes = preview.querySelector('img').sizes;
    next.srcset = choice.dataset.sources;
    next.src = choice.href;
    try {
      await next.decode();
    } catch {
      // A failed preview must not leave the screenshot link pointing elsewhere.
      if (pending === next) {
        preview.removeAttribute('aria-busy');
        pending = null;
        choice.removeAttribute('role');
        choice.removeAttribute('aria-pressed');
        choice.dataset.failed = 'true';
      }
      return;
    }
    if (pending !== next) return;
    selected.setAttribute('aria-pressed', 'false');
    selected = choice;
    selected.setAttribute('aria-pressed', 'true');
    preview.href = choice.href;
    preview.replaceChildren(next);
    preview.removeAttribute('aria-busy');
    pending = null;
  }
  for (const [index, choice] of choices.entries()) {
    choice.setAttribute('role', 'button');
    choice.setAttribute('aria-pressed', String(choice === selected));
    choice.addEventListener('click', event => {
      if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey || choice.dataset.failed) return;
      event.preventDefault();
      showPreview(choice);
    });
    choice.addEventListener('keydown', event => {
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      if (event.key === ' ' && !choice.dataset.failed) {
        event.preventDefault();
        showPreview(choice);
        return;
      }
      const target = {ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: choices.length - 1}[event.key];
      if (!Number.isInteger(target)) return;
      event.preventDefault();
      const next = choices[(target + choices.length) % choices.length];
      next.focus({preventScroll: true});
      if (!next.dataset.failed) showPreview(next);
    });
  }
}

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
