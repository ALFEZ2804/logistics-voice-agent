const MAX_BYTES = 10 * 1024 * 1024;
const MAX_PAGES = 60;
const MAX_CHARS = 160000;
const PDFJS_VERSION = "6.5.438";

export async function extractPdfPages(file) {
  if (file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) throw new Error("Selecciona un archivo PDF.");
  if (file.size > MAX_BYTES) throw new Error("El PDF supera el límite de 10 MiB.");
  const pdfjs = await import(`https://cdn.jsdelivr.net/npm/pdfjs-dist@${PDFJS_VERSION}/build/pdf.min.mjs`);
  pdfjs.GlobalWorkerOptions.workerSrc = `https://cdn.jsdelivr.net/npm/pdfjs-dist@${PDFJS_VERSION}/build/pdf.worker.min.mjs`;
  const controller = new AbortController(); const timeout = setTimeout(() => controller.abort(), 15000);
  let loadingTask;
  try {
    loadingTask = pdfjs.getDocument({ data: new Uint8Array(await file.arrayBuffer()) });
    const pdf = await Promise.race([loadingTask.promise, new Promise((_, reject) => controller.signal.addEventListener("abort", () => reject(new Error("La lectura del PDF tardó demasiado.")), { once: true }))]);
    if (pdf.numPages < 1 || pdf.numPages > MAX_PAGES) throw new Error("El PDF debe tener entre 1 y 60 páginas.");
    const pages = []; let total = 0;
    for (let pageNumber = 1; pageNumber <= pdf.numPages; pageNumber += 1) {
      const page = await pdf.getPage(pageNumber); const content = await page.getTextContent(); let text = "";
      for (const item of content.items) { if (typeof item.str === "string") text += `${item.str}${item.hasEOL ? "\n" : " "}`; }
      total += text.length; if (total > MAX_CHARS) throw new Error("El texto extraído supera el límite de 160.000 caracteres."); pages.push({ page: pageNumber, text });
    }
    if (!pages.some(({ text }) => text.trim())) throw new Error("Este PDF no contiene texto seleccionable; los PDF escaneados quedan fuera de esta demo.");
    return pages;
  } catch (error) { if (error?.name === "PasswordException") throw new Error("El PDF está protegido con contraseña."); throw error; }
  finally { clearTimeout(timeout); await loadingTask?.destroy().catch(() => {}); }
}
