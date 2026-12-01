// 同文件数据流示例：write / read / return / recv / param 五类边齐全
import { load, pad } from './util'

export function show(total) {
  const raw = load()            // recv：load() → raw（resolved）
  const label = pad(total)      // recv：pad() → label；param：total → pad.n
  const out = raw + ':' + label // read：raw / label
  return out                    // return：out
}
