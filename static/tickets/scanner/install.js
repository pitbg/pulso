if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register(document.currentScript.dataset.workerUrl).catch(() => {
        // The scanner remains usable in the browser if registration fails.
    });
}
