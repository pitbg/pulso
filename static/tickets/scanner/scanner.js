(() => {
    const root = document.querySelector("[data-scanner]");
    const form = root.querySelector("[data-scan-form]");
    const performance = form.elements.performance;
    const manualCode = form.elements.code;
    const submit = root.querySelector("[data-submit]");
    const result = root.querySelector("[data-result]");
    const viewfinder = root.querySelector("[data-viewfinder]");
    const video = root.querySelector("[data-video]");
    const placeholder = root.querySelector("[data-camera-placeholder]");
    const pausedLabel = root.querySelector("[data-paused]");
    const cameraMessage = root.querySelector("[data-camera-message]");
    const startButton = root.querySelector("[data-start-camera]");
    const stopButton = root.querySelector("[data-stop-camera]");
    const nextButton = root.querySelector("[data-next-scan]");
    const canvas = document.createElement("canvas");
    const context = canvas.getContext("2d", { willReadFrequently: true });

    const messages = new Map([
        ["accepted", ["Entrada válida", "Se ha registrado el acceso."]],
        ["already_used", ["Entrada ya utilizada", "Esta entrada ya se validó."]],
        ["wrong_date", ["Fecha incorrecta", "La entrada pertenece a otra fecha. Revisa la fecha seleccionada."]],
        ["unavailable", ["Entrada no válida", "La entrada está anulada o su pago no está confirmado."]],
        ["unknown", ["Código no encontrado", "Comprueba el código o vuelve a escanear la entrada."]],
        ["invalid_code", ["Código incorrecto", "Lee el QR de la entrada o introduce su código completo."]],
        ["invalid_date", ["Selecciona una fecha", "Elige la fecha que quieres validar."]],
        ["forbidden", ["Acceso denegado", "Esta cuenta no puede validar entradas."]],
        ["connection", ["No se pudo validar", "Revisa la conexión y vuelve a escanear la entrada para consultar su estado."]],
    ]);

    let stream = null;
    let cameraSession = 0;
    let paused = false;
    let frame = null;
    let lastReadAt = 0;
    let pending = false;
    let nativeDetector = null;

    if ("BarcodeDetector" in window) {
        try {
            nativeDetector = new window.BarcodeDetector({ formats: ["qr_code"] });
        } catch {
            // Some browsers expose the constructor without supporting QR codes.
        }
    }

    function showResult(state, title, detail) {
        const heading = document.createElement("strong");
        heading.textContent = title;
        result.dataset.state = state;
        result.replaceChildren(heading, detail);
    }

    function clearResult() {
        result.replaceChildren();
        delete result.dataset.state;
    }

    function cancelFrame() {
        if (frame !== null) cancelAnimationFrame(frame);
        frame = null;
    }

    function setPaused(value) {
        paused = value;
        nextButton.hidden = !stream || !paused;
        pausedLabel.hidden = !stream || !paused;
        if (paused) cancelFrame();
    }

    async function verify(code) {
        if (pending || !performance.reportValidity()) return;

        const data = new FormData(form);
        data.set("code", code.trim());
        pending = true;
        if (stream) setPaused(true);
        for (const field of [performance, manualCode, submit, nextButton]) field.disabled = true;
        showResult("pending", "Validando entrada…", "");

        try {
            const response = await fetch(form.action, {
                method: "POST",
                body: data,
                credentials: "same-origin",
                headers: { Accept: "application/json" },
                cache: "no-store",
            });
            if (response.status === 401) {
                window.location.assign(root.dataset.loginUrl);
                return;
            }
            const { status, time } = await response.json();
            const [title, detail] = messages.get(status) ?? messages.get("connection");
            const description = status === "already_used" && time ? `Se validó a las ${time}.` : detail;
            showResult(status === "accepted" ? "accepted" : "error", title, description);
            if (status === "accepted") manualCode.value = "";
        } catch {
            showResult("error", ...messages.get("connection"));
        } finally {
            pending = false;
            for (const field of [performance, manualCode, submit, nextButton]) field.disabled = false;
            result.scrollIntoView({ block: "nearest" });
        }
    }

    async function decodeFrame() {
        if (nativeDetector) {
            try {
                const codes = await nativeDetector.detect(video);
                return codes[0]?.rawValue;
            } catch {
                nativeDetector = null;
            }
        }

        const scale = Math.min(1, 640 / Math.max(video.videoWidth, video.videoHeight));
        const width = Math.max(1, Math.round(video.videoWidth * scale));
        const height = Math.max(1, Math.round(video.videoHeight * scale));
        if (canvas.width !== width || canvas.height !== height) {
            canvas.width = width;
            canvas.height = height;
        }
        context.drawImage(video, 0, 0, width, height);
        const pixels = context.getImageData(0, 0, width, height);
        return window.jsQR(pixels.data, width, height)?.data;
    }

    async function readFrame(at) {
        frame = null;
        if (!stream || paused) return;

        if (!pending && at - lastReadAt >= 180 && video.readyState >= 2 && video.videoWidth > 0) {
            const currentStream = stream;
            lastReadAt = at;
            let code;
            try {
                code = await decodeFrame();
            } catch {
                if (stream !== currentStream) return;
                stopCamera();
                cameraMessage.textContent = "No se pudo leer la imagen de la cámara. Puedes validar el código manualmente.";
                return;
            }
            if (stream !== currentStream || paused) return;
            if (code && performance.value) {
                await verify(code);
                return;
            }
        }

        frame = requestAnimationFrame(readFrame);
    }

    function resumeCamera() {
        if (!stream || !performance.reportValidity()) return;
        clearResult();
        setPaused(false);
        cancelFrame();
        frame = requestAnimationFrame(readFrame);
    }

    function stopCamera() {
        cameraSession += 1;
        cancelFrame();
        if (stream) stream.getTracks().forEach((track) => track.stop());
        stream = null;
        video.srcObject = null;
        delete viewfinder.dataset.active;
        placeholder.hidden = false;
        startButton.hidden = false;
        startButton.disabled = false;
        stopButton.hidden = true;
        setPaused(false);
    }

    async function startCamera() {
        if (!performance.reportValidity()) return;
        if (!navigator.mediaDevices?.getUserMedia || (!nativeDetector && (!context || !window.jsQR))) {
            cameraMessage.textContent = "La cámara necesita un navegador compatible y una conexión HTTPS. También puedes introducir el código.";
            return;
        }

        cameraMessage.textContent = "";
        const session = ++cameraSession;
        startButton.disabled = true;
        try {
            const acquired = await navigator.mediaDevices.getUserMedia({
                audio: false,
                video: { facingMode: { ideal: "environment" } },
            });
            if (session !== cameraSession) {
                acquired.getTracks().forEach((track) => track.stop());
                return;
            }
            stream = acquired;
            video.srcObject = stream;
            viewfinder.dataset.active = "";
            await video.play();
            if (session !== cameraSession) return;
            placeholder.hidden = true;
            startButton.hidden = true;
            stopButton.hidden = false;
            resumeCamera();
        } catch {
            if (session !== cameraSession) return;
            stopCamera();
            cameraMessage.textContent = "No se pudo abrir la cámara. Revisa los permisos del navegador o introduce el código manualmente.";
        }
    }

    form.addEventListener("submit", (event) => {
        event.preventDefault();
        verify(manualCode.value);
    });
    performance.addEventListener("change", () => {
        clearResult();
        if (stream) setPaused(true);
    });
    startButton.addEventListener("click", startCamera);
    stopButton.addEventListener("click", stopCamera);
    nextButton.addEventListener("click", resumeCamera);
    window.addEventListener("pagehide", stopCamera);
    document.addEventListener("visibilitychange", () => {
        if (document.hidden && stream) stopCamera();
    });
})();
