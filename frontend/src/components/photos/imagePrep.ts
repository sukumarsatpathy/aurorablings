/**
 * Make a phone photo ready to send for printing.
 *
 * Print needs real pixels, so this only steps in when a file is very large:
 * it scales the long edge to 4000 px at high quality. Anything the browser
 * can't decode (e.g. HEIC on some phones) goes up untouched — the server
 * converts it.
 */
export async function prepareForPrint(file: File): Promise<Blob> {
  const LIMIT = 8 * 1024 * 1024;
  const MAX_EDGE = 4000;
  if (file.size <= LIMIT && /jpe?g|png|webp/i.test(file.type)) return file;
  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, MAX_EDGE / Math.max(bitmap.width, bitmap.height));
    if (scale === 1 && file.size <= 20 * 1024 * 1024) {
      bitmap.close?.();
      return file;
    }
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    const ctx = canvas.getContext('2d');
    if (!ctx) return file;
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close?.();
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.92));
    return blob || file;
  } catch {
    return file;
  }
}
