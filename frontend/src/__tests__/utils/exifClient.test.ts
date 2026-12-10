import { describe, expect, it } from 'vitest'
import { extractClientExif, parseExifFromArrayBuffer } from '../../utils/exifClient'

/**
 * 构造包含标准 APP1 Exif (DateTimeOriginal + GPSInfo) 的最小合法 JPEG 二进制缓冲区，
 * 支持 Little-Endian (II) 与 Big-Endian (MM) 两种常见手机字节序。
 */
function buildTestJpegWithExif(opts: {
  littleEndian: boolean
  dateTimeOriginal?: string
  lat?: { deg: number; min: number; sec: number; ref: 'N' | 'S' }
  lng?: { deg: number; min: number; sec: number; ref: 'E' | 'W' }
}): ArrayBuffer {
  const le = opts.littleEndian
  const buf = new ArrayBuffer(512)
  const view = new DataView(buf)
  const u8 = new Uint8Array(buf)

  const writeU16 = (off: number, v: number) => view.setUint16(off, v, le)
  const writeU32 = (off: number, v: number) => view.setUint32(off, v, le)
  const writeStr = (off: number, s: string) => {
    for (let i = 0; i < s.length; i++) u8[off + i] = s.charCodeAt(i)
  }

  // SOI + APP1 marker + length placeholder + "Exif\0\0"
  u8[0] = 0xff
  u8[1] = 0xd8
  u8[2] = 0xff
  u8[3] = 0xe1
  writeStr(6, 'Exif')
  u8[10] = 0
  u8[11] = 0

  const tiffStart = 12
  // Byte order: II (0x4949) or MM (0x4D4D)
  writeStr(tiffStart, le ? 'II' : 'MM')
  writeU16(tiffStart + 2, 42)
  writeU32(tiffStart + 4, 8) // IFD0 offset = 8

  // IFD0 at tiffStart + 8: 2 entries (ExifIFDPointer + GPSInfoIFDPointer)
  const ifd0 = tiffStart + 8
  const exifIfdOffset = 8 + 2 + 2 * 12 + 4 // = 38
  const gpsIfdOffset = exifIfdOffset + 2 + 1 * 12 + 4 // = 56
  let dataCursor = gpsIfdOffset + 2 + 4 * 12 + 4 // = 110

  writeU16(ifd0, 2)
  // Entry 1: ExifIFDPointer (0x8769), LONG (4), count 1
  writeU16(ifd0 + 2, 0x8769)
  writeU16(ifd0 + 4, 4)
  writeU32(ifd0 + 6, 1)
  writeU32(ifd0 + 10, exifIfdOffset)
  // Entry 2: GPSInfoIFDPointer (0x8825), LONG (4), count 1
  writeU16(ifd0 + 14, 0x8825)
  writeU16(ifd0 + 16, 4)
  writeU32(ifd0 + 18, 1)
  writeU32(ifd0 + 22, gpsIfdOffset)
  writeU32(ifd0 + 26, 0) // next IFD

  // ExifIFD: DateTimeOriginal (0x9003)
  const exifIfd = tiffStart + exifIfdOffset
  if (opts.dateTimeOriginal) {
    const dtOffset = dataCursor
    const str = `${opts.dateTimeOriginal}\0`
    writeStr(tiffStart + dtOffset, str)
    dataCursor += str.length + (str.length % 2)

    writeU16(exifIfd, 1)
    writeU16(exifIfd + 2, 0x9003)
    writeU16(exifIfd + 4, 2) // ASCII
    writeU32(exifIfd + 6, str.length)
    writeU32(exifIfd + 10, dtOffset)
    writeU32(exifIfd + 14, 0)
  } else {
    writeU16(exifIfd, 0)
    writeU32(exifIfd + 2, 0)
  }

  // GPS IFD
  const gpsIfd = tiffStart + gpsIfdOffset
  if (opts.lat && opts.lng) {
    const latOffset = dataCursor
    writeU32(tiffStart + latOffset, opts.lat.deg)
    writeU32(tiffStart + latOffset + 4, 1)
    writeU32(tiffStart + latOffset + 8, opts.lat.min)
    writeU32(tiffStart + latOffset + 12, 1)
    writeU32(tiffStart + latOffset + 16, Math.round(opts.lat.sec * 100))
    writeU32(tiffStart + latOffset + 20, 100)
    dataCursor += 24

    const lngOffset = dataCursor
    writeU32(tiffStart + lngOffset, opts.lng.deg)
    writeU32(tiffStart + lngOffset + 4, 1)
    writeU32(tiffStart + lngOffset + 8, opts.lng.min)
    writeU32(tiffStart + lngOffset + 12, 1)
    writeU32(tiffStart + lngOffset + 16, Math.round(opts.lng.sec * 100))
    writeU32(tiffStart + lngOffset + 20, 100)
    dataCursor += 24

    writeU16(gpsIfd, 4)
    // 0x0001 GPSLatitudeRef (inline ASCII 2 bytes)
    writeU16(gpsIfd + 2, 0x0001)
    writeU16(gpsIfd + 4, 2)
    writeU32(gpsIfd + 6, 2)
    u8[gpsIfd + 10] = opts.lat.ref.charCodeAt(0)
    u8[gpsIfd + 11] = 0
    // 0x0002 GPSLatitude (3 RATIONALs)
    writeU16(gpsIfd + 14, 0x0002)
    writeU16(gpsIfd + 16, 5)
    writeU32(gpsIfd + 18, 3)
    writeU32(gpsIfd + 22, latOffset)
    // 0x0003 GPSLongitudeRef
    writeU16(gpsIfd + 26, 0x0003)
    writeU16(gpsIfd + 28, 2)
    writeU32(gpsIfd + 30, 2)
    u8[gpsIfd + 34] = opts.lng.ref.charCodeAt(0)
    u8[gpsIfd + 35] = 0
    // 0x0004 GPSLongitude
    writeU16(gpsIfd + 38, 0x0004)
    writeU16(gpsIfd + 40, 5)
    writeU32(gpsIfd + 42, 3)
    writeU32(gpsIfd + 46, lngOffset)
    writeU32(gpsIfd + 50, 0)
  } else {
    writeU16(gpsIfd, 0)
    writeU32(gpsIfd + 2, 0)
  }

  // APP1 length (big-endian, includes the 2 length bytes)
  const app1PayloadLen = tiffStart + dataCursor - 4
  view.setUint16(4, app1PayloadLen, false)

  // EOI
  const end = tiffStart + dataCursor
  u8[end] = 0xff
  u8[end + 1] = 0xd9
  return buf.slice(0, end + 2)
}

describe('exifClient', () => {
  it('parses DateTimeOriginal and N/E GPS coordinates from Little-Endian JPEG EXIF', () => {
    const ab = buildTestJpegWithExif({
      littleEndian: true,
      dateTimeOriginal: '2026:12:09 17:02:23',
      lat: { deg: 29, min: 37, sec: 55.56, ref: 'N' },
      lng: { deg: 94, min: 22, sec: 18.12, ref: 'E' },
    })

    const res = parseExifFromArrayBuffer(ab)
    expect(res.localDay).toBe('2026-12-09')
    expect(res.takenAtIso).toBeTruthy()
    expect(res.timeSource).toBe('exif')
    expect(res.latitude).toBeCloseTo(29.6321, 4)
    expect(res.longitude).toBeCloseTo(94.3717, 4)
  })

  it('parses S/W negative GPS coordinates from Big-Endian JPEG EXIF', () => {
    const ab = buildTestJpegWithExif({
      littleEndian: false,
      dateTimeOriginal: '2026:07:15 08:30:00',
      lat: { deg: 33, min: 52, sec: 0, ref: 'S' },
      lng: { deg: 70, min: 39, sec: 0, ref: 'W' },
    })

    const res = parseExifFromArrayBuffer(ab)
    expect(res.localDay).toBe('2026-07-15')
    expect(res.latitude).toBeCloseTo(-33.866667, 4)
    expect(res.longitude).toBeCloseTo(-70.65, 4)
  })

  it('flags missing EXIF time and GPS cleanly while preserving fileLastModifiedIso as hint (e.g. WeChat photo)', async () => {
    const ts = new Date(2026, 10, 28, 14, 10, 0).getTime()
    const file = new File([new Uint8Array([0xff, 0xd8, 0xff, 0xd9])], 'wechat.jpg', {
      type: 'image/jpeg',
      lastModified: ts,
    })

    const res = await extractClientExif(file)
    expect(res.timeSource).toBe('none')
    expect(res.hasExifTime).toBe(false)
    expect(res.hasExifGps).toBe(false)
    expect(res.takenAtIso).toBeNull()
    expect(res.localDay).toBeNull()
    expect(res.latitude).toBeNull()
    expect(res.longitude).toBeNull()
    expect(res.fileLastModifiedIso).toBeTruthy()
  })
})
