import type { ISeriesPrimitiveAxisView } from 'lightweight-charts';

/** Native price/time axis views use the library's unfixed collision-aware
 * placement. The tick marks still identify each exact underlying coordinate. */
export function axisBadge(coordinate:()=>number|null,text:string,color:string,extent:()=>number):ISeriesPrimitiveAxisView {
  const rgb=/^#[0-9a-f]{6}$/i.test(color)?[1,3,5].map(i=>parseInt(color.slice(i,i+2),16)):null;
  const dark=rgb!==null&&(.2126*rgb[0]+.7152*rgb[1]+.0722*rgb[2])>155;
  return {coordinate:()=>coordinate()??-10000,text:()=>text,backColor:()=>color,
    textColor:()=>dark?'#090d16':'#f8fafc',visible:()=>{const c=coordinate();return c!==null&&Number.isFinite(c)&&c>=0&&c<=extent();},tickVisible:()=>true};
}

/** Axis badges are display labels, not stored values. Match the normal
 * currency price scale while preserving raw model and drawing coordinates. */
export function axisPriceText(price:number):string {
  return price.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:Math.abs(price)<1?4:2});
}
