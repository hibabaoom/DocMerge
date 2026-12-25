"use strict";

const processingForm = document.querySelector("#processing-form");
const uploadMode = processingForm.dataset.uploadMode;
const fileInput = document.querySelector("#file-input");
const browseButton = document.querySelector("#browse-files");
const dropZone = document.querySelector("#drop-zone");
const uploadControls = document.querySelector("#upload-controls");
const fileList = document.querySelector("#file-list");
const accessGate = document.querySelector("#access-gate");
const accessCodeInput = document.querySelector("#access-code");
const verifyAccessButton = document.querySelector("#verify-access");
const accessStatus = document.querySelector("#access-status");
const instructions = document.querySelector("#instructions");
const processButton = document.querySelector("#process-files");
const processButtonLabel = document.querySelector(".process-button-label");
const uploadStatus = document.querySelector("#upload-status");
const processStatus = document.querySelector("#process-status");
const resultSection = document.querySelector("#result-section");
const resultImage = document.querySelector("#result-image");
const resultPdf = document.querySelector("#result-pdf");
const downloadResult = document.querySelector("#download-result");
const resultFilename = document.querySelector("#result-filename");

const allowedExtensions = new Set(["jpg", "jpeg", "png", "pdf"]);
const maxFileBytes = 20 * 1024 * 1024;
const maxRequestBytes = 50 * 1024 * 1024;
const maxFiles = 20;
let selectedFiles = [];
let resultUrl = null;
let isProcessing = false;
let uploadPrefix = "";

function setStatus(element, message, kind = "") {
  element.textContent = message;
  element.classList.toggle("is-error", kind === "error");
  element.classList.toggle("is-success", kind === "success");
}

function extensionOf(file) {
  return file.name.split(".").pop().toLowerCase();
}

function formatSize(bytes) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function clearResult() {
  if (!resultUrl) return;
  URL.revokeObjectURL(resultUrl);
  resultUrl = null;
  resultImage.removeAttribute("src");
  resultPdf.removeAttribute("src");
  resultImage.hidden = true;
  resultPdf.hidden = true;
  resultSection.hidden = true;
  downloadResult.removeAttribute("href");
  downloadResult.removeAttribute("download");
  resultFilename.textContent = "";
}

function updateProcessButton() {
  processButton.disabled = isProcessing
    || selectedFiles.length === 0
    || !instructions.value.trim()
    || Boolean(selectedFilesError())
    || (uploadMode === "blob" && !uploadPrefix);
}

function selectedFilesError() {
  if (selectedFiles.length > maxFiles) return `Choose no more than ${maxFiles} files at a time.`;
  if (selectedFiles.some(({ file }) => file.size > maxFileBytes)) {
    return "Each uploaded file must be 20 MB or smaller.";
  }
  const totalSize = selectedFiles.reduce((total, { file }) => total + file.size, 0);
  if (totalSize > maxRequestBytes) return "The combined upload size must be 50 MB or smaller.";
  return "";
}

function renderFiles() {
  fileList.replaceChildren();
  const fragment = document.createDocumentFragment();

  selectedFiles.forEach((entry, index) => {
    const extension = extensionOf(entry.file);
    const card = document.createElement("article");
    card.className = "file-card";

    const preview = document.createElement("div");
    preview.className = "file-visual";
    if (extension === "pdf") {
      const frame = document.createElement("iframe");
      frame.title = `PDF preview: ${entry.file.name}`;
      frame.src = entry.previewUrl;
      preview.append(frame);
    } else {
      const image = document.createElement("img");
      image.src = entry.previewUrl;
      image.alt = `Preview: ${entry.file.name}`;
      preview.append(image);
    }

    const details = document.createElement("div");
    details.className = "file-details";
    const name = document.createElement("p");
    name.className = "file-name";
    name.textContent = entry.file.name;
    const size = document.createElement("p");
    size.className = "file-size";
    size.textContent = `${extension.toUpperCase()} · ${formatSize(entry.file.size)}`;
    details.append(name, size);

    const remove = document.createElement("button");
    remove.className = "remove-file";
    remove.type = "button";
    remove.setAttribute("aria-label", `Remove ${entry.file.name}`);
    remove.textContent = "×";
    remove.disabled = isProcessing;
    remove.addEventListener("click", () => {
      if (isProcessing) return;
      URL.revokeObjectURL(entry.previewUrl);
      selectedFiles.splice(index, 1);
      clearResult();
      renderFiles();
      updateProcessButton();
      setStatus(uploadStatus, selectedFiles.length
        ? `${selectedFiles.length} ${selectedFiles.length === 1 ? "file" : "files"} selected.`
        : "Choose one or more files to get started.", selectedFiles.length ? "success" : "");
    });

    card.append(preview, details, remove);
    fragment.append(card);
  });

  fileList.append(fragment);
  fileList.hidden = selectedFiles.length === 0;
}

function handleFiles(files) {
  if (isProcessing) return;

  const incoming = [...files];
  const supported = incoming.filter((file) => allowedExtensions.has(extensionOf(file)));
  const unsupportedCount = incoming.length - supported.length;

  supported.forEach((file) => {
    selectedFiles.push({ file, previewUrl: URL.createObjectURL(file) });
  });

  if (supported.length) {
    clearResult();
    renderFiles();
    const limitError = selectedFilesError();
    setStatus(
      uploadStatus,
      limitError || `${selectedFiles.length} ${selectedFiles.length === 1 ? "file" : "files"} selected.`,
      limitError ? "error" : "success",
    );
  }
  if (unsupportedCount) {
    setStatus(uploadStatus, `${unsupportedCount} unsupported ${unsupportedCount === 1 ? "file was" : "files were"} skipped. Choose JPG, JPEG, PNG, or PDF.`, "error");
  } else if (!incoming.length) {
    return;
  }

  updateProcessButton();
}

function setBusy(busy) {
  isProcessing = busy;
  fileInput.disabled = busy;
  browseButton.disabled = busy;
  instructions.disabled = busy;
  dropZone.classList.toggle("is-busy", busy);
  dropZone.setAttribute("aria-disabled", String(busy));
  renderFiles();
  updateProcessButton();
  processButtonLabel.textContent = busy ? "Processing…" : "Process files";
}

function resultExtension(contentType) {
  if (contentType === "application/pdf") return "pdf";
  if (contentType === "image/jpeg") return "jpg";
  if (contentType === "image/webp") return "webp";
  if (contentType === "image/gif") return "gif";
  if (contentType === "image/png") return "png";
  return "png";
}

function displayResult(blob, contentType) {
  resultUrl = URL.createObjectURL(blob);
  resultImage.hidden = true;
  resultPdf.hidden = true;

  if (contentType === "application/pdf") {
    resultPdf.src = resultUrl;
    resultPdf.hidden = false;
  } else {
    resultImage.src = resultUrl;
    resultImage.hidden = false;
  }

  const filename = `docmerge-result.${resultExtension(contentType)}`;
  resultFilename.textContent = filename;
  downloadResult.href = resultUrl;
  downloadResult.download = filename;
  resultSection.hidden = false;
  resultSection.scrollIntoView({ behavior: "smooth", block: "center" });
}

async function responseError(response) {
  try {
    const payload = await response.json();
    if (payload && typeof payload.detail === "string") return payload.detail;
    if (payload && typeof payload.error === "string") return payload.error;
  } catch (error) {
    if (!(error instanceof SyntaxError)) throw error;
  }

  if (response.status === 404 || response.status === 501) {
    return "File processing isn't connected yet.";
  }
  return `Processing failed (${response.status}). Please try again.`;
}

async function readJsonError(response) {
  try {
    const payload = await response.json();
    if (payload && typeof payload.detail === "string") return payload.detail;
  } catch (error) {
    if (!(error instanceof SyntaxError)) throw error;
  }
  return `Upload access could not be verified (${response.status}). Please try again.`;
}

async function refreshUploadAccess() {
  if (uploadMode !== "blob") return;
  try {
    const response = await fetch("/api/access/status", { cache: "no-store" });
    if (!response.ok) throw new Error(await readJsonError(response));
    const status = await response.json();
    if (!status.configured) {
      uploadPrefix = "";
      accessGate.hidden = false;
      uploadControls.hidden = true;
      accessCodeInput.disabled = true;
      verifyAccessButton.disabled = true;
      setStatus(accessStatus, "Uploads are not configured yet. Please contact the site owner.", "error");
    } else if (status.authenticated && typeof status.upload_prefix === "string") {
      uploadPrefix = status.upload_prefix;
      accessGate.hidden = true;
      uploadControls.hidden = false;
      setStatus(accessStatus, "Uploads unlocked for this session.", "success");
    } else {
      uploadPrefix = "";
      accessGate.hidden = false;
      uploadControls.hidden = true;
      setStatus(accessStatus, "Enter your access code to unlock uploads.");
    }
  } catch (error) {
    uploadPrefix = "";
    accessGate.hidden = false;
    uploadControls.hidden = true;
    setStatus(
      accessStatus,
      error instanceof Error ? error.message : "Upload access could not be checked. Please try again.",
      "error",
    );
  }
  updateProcessButton();
}

async function verifyUploadAccess() {
  if (uploadMode !== "blob" || !accessCodeInput.value || verifyAccessButton.disabled) return;
  verifyAccessButton.disabled = true;
  setStatus(accessStatus, "Checking your access code…");
  try {
    const response = await fetch("/api/access/verify", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ access_code: accessCodeInput.value }),
      cache: "no-store",
    });
    if (!response.ok) throw new Error(await readJsonError(response));
    const status = await response.json();
    accessCodeInput.value = "";
    uploadPrefix = status.upload_prefix;
    accessGate.hidden = true;
    uploadControls.hidden = false;
    setStatus(accessStatus, "Uploads unlocked for this session.", "success");
  } catch (error) {
    setStatus(
      accessStatus,
      error instanceof Error ? error.message : "The access code could not be verified.",
      "error",
    );
  } finally {
    if (!accessCodeInput.disabled) verifyAccessButton.disabled = false;
    updateProcessButton();
  }
}

async function cleanupBlobUploads(pathnames) {
  if (!pathnames.length) return;
  const response = await fetch("/api/blob/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pathnames }),
  });
  if (!response.ok) throw new Error(await responseError(response));
}

function safeBlobFilename(filename) {
  return filename.replace(/[\\/]/g, "_").replace(/^\.+$/, "_");
}

function mimeTypeFor(file) {
  const extension = extensionOf(file);
  if (extension === "pdf") return "application/pdf";
  if (extension === "jpg" || extension === "jpeg") return "image/jpeg";
  return "image/png";
}

processingForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (isProcessing || selectedFiles.length === 0 || !instructions.value.trim()) return;
  const limitError = selectedFilesError();
  if (limitError) {
    setStatus(uploadStatus, limitError, "error");
    return;
  }

  clearResult();
  setBusy(true);
  processingForm.setAttribute("aria-busy", "true");
  setStatus(processStatus, "Uploading and processing your files. Large PDFs may take a little longer.");

  const uploadedPathnames = [];
  try {
    let response;
    if (uploadMode === "blob") {
      const { upload } = await import("/static/js/blob-client.js");
      for (const [index, entry] of selectedFiles.entries()) {
        setStatus(
          processStatus,
          `Uploading file ${index + 1} of ${selectedFiles.length}…`,
        );
        const file = entry.file;
        const contentType = mimeTypeFor(file);
        const uploadFile = file.type === contentType
          ? file
          : new File([file], file.name, { type: contentType });
        const storedFile = await upload(
          `${uploadPrefix}${safeBlobFilename(file.name)}`,
          uploadFile,
          {
            access: "private",
            handleUploadUrl: "/api/blob/upload",
          },
        );
        uploadedPathnames.push(storedFile.pathname);
      }

      setStatus(processStatus, "Processing your private uploads…");
      response = await fetch("/api/process", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          instructions: instructions.value.trim(),
          files: selectedFiles.map(({ file }, index) => ({
            pathname: uploadedPathnames[index],
            filename: file.name,
            size: file.size,
          })),
        }),
      });
    } else {
      const formData = new FormData();
      selectedFiles.forEach(({ file }) => formData.append("files", file));
      formData.append("instructions", instructions.value.trim());
      response = await fetch("/api/process", { method: "POST", body: formData });
    }
    if (!response.ok) {
      throw new Error(await responseError(response));
    }

    const blob = await response.blob();
    const contentType = (blob.type || response.headers.get("content-type") || "")
      .split(";")[0]
      .trim()
      .toLowerCase();
    if (!blob.size || !(contentType.startsWith("image/") || contentType === "application/pdf")) {
      throw new Error("The processing service returned an invalid image or PDF result.");
    }

    displayResult(blob, contentType);
    setStatus(processStatus, "Your result is ready to download.", "success");
  } catch (error) {
    let message = error instanceof Error
      ? error.message
      : "Your files could not be processed. Please try again.";
    if (uploadedPathnames.length && uploadMode === "blob") {
      try {
        await cleanupBlobUploads(uploadedPathnames);
      } catch (cleanupError) {
        message += " Some temporary uploads could not be removed. Please contact the site owner.";
      }
    }
    setStatus(processStatus, message, "error");
  } finally {
    processingForm.setAttribute("aria-busy", "false");
    setBusy(false);
  }
});

if (uploadMode === "blob") {
  refreshUploadAccess();
  verifyAccessButton.addEventListener("click", verifyUploadAccess);
  accessCodeInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      verifyUploadAccess();
    }
  });
}

fileInput.addEventListener("change", () => {
  handleFiles(fileInput.files);
  fileInput.value = "";
});
browseButton.addEventListener("click", () => fileInput.click());
dropZone.addEventListener("click", (event) => {
  if (isProcessing || event.target.closest("button")) return;
  fileInput.click();
});
dropZone.addEventListener("keydown", (event) => {
  if (isProcessing) return;
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    fileInput.click();
  }
});
dropZone.addEventListener("dragover", (event) => {
  event.preventDefault();
  if (!isProcessing) dropZone.classList.add("is-dragging");
});
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("is-dragging"));
dropZone.addEventListener("drop", (event) => {
  event.preventDefault();
  dropZone.classList.remove("is-dragging");
  handleFiles(event.dataTransfer.files);
});
instructions.addEventListener("input", () => {
  const hasResult = Boolean(resultUrl);
  clearResult();
  updateProcessButton();
  if (hasResult) setStatus(processStatus, "Instructions changed. Process the files again for an updated result.");
});
window.addEventListener("beforeunload", () => {
  selectedFiles.forEach(({ previewUrl }) => URL.revokeObjectURL(previewUrl));
  if (resultUrl) URL.revokeObjectURL(resultUrl);
});
