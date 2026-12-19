/** A plain picture with a line of text, such as "Episode #12", for media without a picture of its own. It is made
 *  here rather than fetched, so the browser asks no other host for it. */
export function placeholderImage(text: string, width = 640, height = 360): string {
    const escaped = text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">`
        + `<rect width="100%" height="100%" fill="#d4d4d8"/>`
        + `<text x="50%" y="50%" fill="#52525b" font-family="system-ui, sans-serif" font-size="${Math.round(height / 9)}" `
        + `text-anchor="middle" dominant-baseline="central">${escaped}</text></svg>`
    return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
}
