/**
 * 浏览器端零上传快速 EXIF 解析器（仅读取文件头前 512KB）：
 * - 支持标准 JPEG 与现代手机多图容器 MPO（FF D8 ... FF E1 Exif\0\0）
 * - 支持 WebP (RIFF EXIF) 与 PNG (eXIf) 块
 * - 支持 Little-Endian (II) 与 Big-Endian (MM) TIFF 字节序
 * - 提取拍摄时间（DateTimeOriginal > DateTimeDigitized > DateTime）与 WGS-84 GPS 经纬度
 * - 绝不把 file.lastModified 冒充为 EXIF 拍摄时间，确保无信息照片被准确挑出并提示
 */

export interface ClientExifResult {
  takenAtIso: string | null
  localDay: string | null
  latitude: number | null
  longitude: number | null
  timeSource: 'exif' | 'none'
  hasExifTime: boolean
  hasExifGps: boolean
  fileLastModifiedIso: string | null
}

const MAX_HEADER_BYTES = 512 * 1024

function readAscii(view: DataView, start: number, len: number): string {
  const end = Math.min(view.byteLength, start + len)
  let out = ''
  for (let i = start; i < end; i++) {
    const c = view.getUint8(i)
    if (c === 0) break
    out += String.fromCharCode(c)
  }
  return out.trim()
}

function parseExifDateString(raw: string): { iso: string; localDay: string } | null {
  const m = raw.trim().match(/^(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})/)
  if (!m) return null
  const year = Number(m[1])
  const month = Number(m[2])
  const day = Number(m[3])
  const hour = Number(m[4])
  const minute = Number(m[5])
  const second = Number(m[6])
  if (year < 1970 || year > 2150 || month < 1 || month > 12 || day < 1 || day > 31) {
    return null
  }
  const dt = new Date(year, month - 1, day, hour, minute, second)
  if (Number.isNaN(dt.getTime())) return null
  const pad = (n: number) => String(n).padStart(2, '0')
  return {
    iso: dt.toISOString(),
    localDay: `${year}-${pad(month)}-${pad(day)}`,
  }
}

function readRational(view: DataView, offset: number, littleEndian: boolean): number | null {
  if (offset < 0 || offset + 8 > view.byteLength) return null
  const num = view.getUint32(offset, littleEndian)
  const den = view.getUint32(offset + 4, littleEndian)
  if (den === 0) return null
  return num / den
}

function readDms(view: DataView, offset: number, littleEndian: boolean): number | null {
  const d = readRational(view, offset, littleEndian)
  const m = readRational(view, offset + 8, littleEndian)
  const s = readRational(view, offset + 16, littleEndian)
  if (d == null || m == null || s == null) return null
  const val = d + m / 60 + s / 3600
  return Number.isFinite(val) ? val : null
}

function getEntryValueOffset(
  view: DataView,
  entryOffset: number,
  tiffStart: number,
  type: number,
  count: number,
  littleEndian: boolean,
): number {
  const typeSizes: Record<number, number> = {
    1: 1, // BYTE
    2: 1, // ASCII
    3: 2, // SHORT
    4: 4, // LONG
    5: 8, // RATIONAL
    7: 1, // UNDEFINED
    9: 4, // SLONG
    10: 8, // SRATIONAL
  }
  const totalBytes = (typeSizes[type] ?? 1) * count
  if (totalBytes <= 4) {
    return entryOffset + 8
  }
  if (entryOffset + 12 > view.byteLength) return -1
  return tiffStart + view.getUint32(entryOffset + 8, littleEndian)
}

function readUIntEntry(
  view: DataView,
  entryOffset: number,
  type: number,
  littleEndian: boolean,
): number | null {
  if (entryOffset + 12 > view.byteLength) return null
  if (type === 3) return view.getUint16(entryOffset + 8, littleEndian)
  if (type === 4) return view.getUint32(entryOffset + 8, littleEndian)
  return null
}

function parseTiffBlock(view: DataView, tiffStart: number): Omit<ClientExifResult, 'fileLastModifiedIso'> {
  const empty: Omit<ClientExifResult, 'fileLastModifiedIso'> = {
    takenAtIso: null,
    localDay: null,
    latitude: null,
    longitude: null,
    timeSource: 'none',
    hasExifTime: false,
    hasExifGps: false,
  }
  if (tiffStart < 0 || tiffStart + 8 > view.byteLength) return empty

  const byteOrder = view.getUint16(tiffStart, false)
  let littleEndian: boolean
  if (byteOrder === 0x4949) {
    littleEndian = true
  } else if (byteOrder === 0x4d4d) {
    littleEndian = false
  } else {
    return empty
  }

  if (view.getUint16(tiffStart + 2, littleEndian) !== 42) return empty
  const ifd0Offset = view.getUint32(tiffStart + 4, littleEndian)
  const ifd0Pos = tiffStart + ifd0Offset
  if (ifd0Pos + 2 > view.byteLength) return empty

  let dateTimeOriginal: string | null = null
  let dateTimeDigitized: string | null = null
  let dateTimeBasic: string | null = null
  let exifIfdOffset: number | null = null
  let gpsIfdOffset: number | null = null

  const ifd0Count = view.getUint16(ifd0Pos, littleEndian)
  for (let i = 0; i < ifd0Count; i++) {
    const entry = ifd0Pos + 2 + i * 12
    if (entry + 12 > view.byteLength) break
    const tag = view.getUint16(entry, littleEndian)
    const type = view.getUint16(entry + 2, littleEndian)
    const count = view.getUint32(entry + 4, littleEndian)

    if (tag === 0x0132 && type === 2) {
      const valOff = getEntryValueOffset(view, entry, tiffStart, type, count, littleEndian)
      if (valOff >= 0) dateTimeBasic = readAscii(view, valOff, count)
    } else if (tag === 0x8769) {
      exifIfdOffset = readUIntEntry(view, entry, type, littleEndian)
    } else if (tag === 0x8825) {
      gpsIfdOffset = readUIntEntry(view, entry, type, littleEndian)
    }
  }

  // Exif sub-IFD (DateTimeOriginal / DateTimeDigitized)
  if (exifIfdOffset !== null) {
    const exifPos = tiffStart + exifIfdOffset
    if (exifPos + 2 <= view.byteLength) {
      const countEntries = view.getUint16(exifPos, littleEndian)
      for (let i = 0; i < countEntries; i++) {
        const entry = exifPos + 2 + i * 12
        if (entry + 12 > view.byteLength) break
        const tag = view.getUint16(entry, littleEndian)
        const type = view.getUint16(entry + 2, littleEndian)
        const count = view.getUint32(entry + 4, littleEndian)
        if ((tag === 0x9003 || tag === 0x9004) && type === 2) {
          const valOff = getEntryValueOffset(view, entry, tiffStart, type, count, littleEndian)
          if (valOff >= 0) {
            const txt = readAscii(view, valOff, count)
            if (tag === 0x9003) dateTimeOriginal = txt
            else dateTimeDigitized = txt
          }
        }
      }
    }
  }

  // GPS sub-IFD
  let latRef = ''
  let lngRef = ''
  let latVal: number | null = null
  let lngVal: number | null = null
  if (gpsIfdOffset !== null) {
    const gpsPos = tiffStart + gpsIfdOffset
    if (gpsPos + 2 <= view.byteLength) {
      const countEntries = view.getUint16(gpsPos, littleEndian)
      for (let i = 0; i < countEntries; i++) {
        const entry = gpsPos + 2 + i * 12
        if (entry + 12 > view.byteLength) break
        const tag = view.getUint16(entry, littleEndian)
        const type = view.getUint16(entry + 2, littleEndian)
        const count = view.getUint32(entry + 4, littleEndian)
        if (tag === 0x0001 && type === 2) {
          const valOff = getEntryValueOffset(view, entry, tiffStart, type, count, littleEndian)
          if (valOff >= 0) latRef = readAscii(view, valOff, count).toUpperCase()
        } else if (tag === 0x0002 && type === 5 && count >= 3) {
          const valOff = getEntryValueOffset(view, entry, tiffStart, type, count, littleEndian)
          if (valOff >= 0) latVal = readDms(view, valOff, littleEndian)
        } else if (tag === 0x0003 && type === 2) {
          const valOff = getEntryValueOffset(view, entry, tiffStart, type, count, littleEndian)
          if (valOff >= 0) lngRef = readAscii(view, valOff, count).toUpperCase()
        } else if (tag === 0x0004 && type === 5 && count >= 3) {
          const valOff = getEntryValueOffset(view, entry, tiffStart, type, count, littleEndian)
          if (valOff >= 0) lngVal = readDms(view, valOff, littleEndian)
        }
      }
    }
  }

  const parsedDate =
    (dateTimeOriginal && parseExifDateString(dateTimeOriginal)) ||
    (dateTimeDigitized && parseExifDateString(dateTimeDigitized)) ||
    (dateTimeBasic && parseExifDateString(dateTimeBasic)) ||
    null

  let latitude: number | null = null
  let longitude: number | null = null
  if (latVal !== null && lngVal !== null) {
    const signedLat = latRef.startsWith('S') ? -latVal : latVal
    const signedLng = lngRef.startsWith('W') ? -lngVal : lngVal
    if (
      Math.abs(signedLat) <= 90 &&
      Math.abs(signedLng) <= 180 &&
      !(Math.abs(signedLat) < 1e-6 && Math.abs(signedLng) < 1e-6)
    ) {
      latitude = Number(signedLat.toFixed(6))
      longitude = Number(signedLng.toFixed(6))
    }
  }

  return {
    takenAtIso: parsedDate?.iso ?? null,
    localDay: parsedDate?.localDay ?? null,
    latitude,
    longitude,
    timeSource: parsedDate ? 'exif' : 'none',
    hasExifTime: Boolean(parsedDate),
    hasExifGps: latitude !== null && longitude !== null,
  }
}

/**
 * 从二进制切片（JPEG / MPO / WebP / PNG）解析 EXIF 时间与 GPS 坐标。
 */
export function parseExifFromArrayBuffer(buffer: ArrayBuffer): ClientExifResult {
  const empty: ClientExifResult = {
    takenAtIso: null,
    localDay: null,
    latitude: null,
    longitude: null,
    timeSource: 'none',
    hasExifTime: false,
    hasExifGps: false,
    fileLastModifiedIso: null,
  }
  if (buffer.byteLength < 12) return empty
  const view = new DataView(buffer)

  // 1. JPEG / MPO: SOI = FF D8
  if (view.getUint16(0, false) === 0xffd8) {
    let offset = 2
    while (offset + 4 <= view.byteLength) {
      if (view.getUint8(offset) !== 0xff) break
      while (offset < view.byteLength && view.getUint8(offset) === 0xff) offset++
      if (offset >= view.byteLength) break
      const marker = view.getUint8(offset)
      offset++
      if (marker === 0xd9 || marker === 0xda) break // EOI / SOS
      if (marker >= 0xd0 && marker <= 0xd8) continue // standalone markers
      if (offset + 2 > view.byteLength) break
      const segLen = view.getUint16(offset, false)
      if (segLen < 2) break
      const payloadStart = offset + 2
      if (marker === 0xe1 && payloadStart + 6 <= view.byteLength) {
        if (readAscii(view, payloadStart, 4) === 'Exif' && view.getUint16(payloadStart + 4, false) === 0) {
          const parsed = parseTiffBlock(view, payloadStart + 6)
          if (parsed.hasExifTime || parsed.hasExifGps) {
            return { ...parsed, fileLastModifiedIso: null }
          }
        }
      }
      offset += segLen
    }
    return empty
  }

  // 2. WebP: RIFF .... WEBP -> EXIF chunk
  if (readAscii(view, 0, 4) === 'RIFF' && readAscii(view, 8, 4) === 'WEBP') {
    let offset = 12
    while (offset + 8 <= view.byteLength) {
      const chunkId = readAscii(view, offset, 4)
      const chunkSize = view.getUint32(offset + 4, true)
      const dataStart = offset + 8
      if (chunkId === 'EXIF' && dataStart + 8 <= view.byteLength) {
        const tiffStart =
          readAscii(view, dataStart, 4) === 'Exif' ? dataStart + 6 : dataStart
        const parsed = parseTiffBlock(view, tiffStart)
        return { ...parsed, fileLastModifiedIso: null }
      }
      offset = dataStart + chunkSize + (chunkSize % 2)
    }
    return empty
  }

  // 3. PNG: 89 50 4E 47 -> eXIf chunk
  if (view.getUint32(0, false) === 0x89504e47) {
    let offset = 8
    while (offset + 12 <= view.byteLength) {
      const chunkLen = view.getUint32(offset, false)
      const chunkType = readAscii(view, offset + 4, 4)
      const dataStart = offset + 8
      if (chunkType === 'eXIf' && dataStart + 8 <= view.byteLength) {
        const parsed = parseTiffBlock(view, dataStart)
        return { ...parsed, fileLastModifiedIso: null }
      }
      if (chunkType === 'IDAT' || chunkType === 'IEND') break
      offset = dataStart + chunkLen + 4
    }
  }

  return empty
}

export async function extractClientExif(file: File): Promise<ClientExifResult> {
  const lmIso =
    typeof file.lastModified === 'number' && file.lastModified > 0
      ? new Date(file.lastModified).toISOString()
      : null

  try {
    const slice = file.slice(0, Math.min(file.size, MAX_HEADER_BYTES))
    const buffer =
      typeof slice.arrayBuffer === 'function'
        ? await slice.arrayBuffer()
        : await new Response(slice).arrayBuffer()
    const parsed = parseExifFromArrayBuffer(buffer)
    return {
      ...parsed,
      fileLastModifiedIso: lmIso,
    }
  } catch {
    return {
      takenAtIso: null,
      localDay: null,
      latitude: null,
      longitude: null,
      timeSource: 'none',
      hasExifTime: false,
      hasExifGps: false,
      fileLastModifiedIso: lmIso,
    }
  }
}
