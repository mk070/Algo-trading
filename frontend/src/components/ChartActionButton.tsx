import { forwardRef, useRef, type ButtonHTMLAttributes } from 'react';

/** Touch drawing gestures can suppress a subsequent native compatibility click.
 * Activate only a deliberate, stationary primary touch release, de-duplicate
 * the corresponding click, and preserve ordinary mouse/keyboard semantics. */
export const ChartActionButton=forwardRef<HTMLButtonElement,Omit<ButtonHTMLAttributes<HTMLButtonElement>,'onClick'|'onPointerDown'|'onPointerUp'|'onPointerCancel'>&{onActivate:()=>void}>(function ChartActionButton({onActivate,disabled,...props},ref){
  const touch=useRef<{id:number;x:number;y:number}|null>(null),lastTouch=useRef(-Infinity);
  return <button {...props} ref={ref} disabled={disabled} onPointerDown={e=>{if(e.pointerType==='touch'&&e.isPrimary&&!disabled)touch.current={id:e.pointerId,x:e.clientX,y:e.clientY};}} onPointerCancel={()=>{touch.current=null;}}
    onPointerUp={e=>{
      const start=touch.current;touch.current=null;
      if(disabled||e.pointerType!=='touch'||!start||start.id!==e.pointerId||Math.hypot(e.clientX-start.x,e.clientY-start.y)>12)return;
      const r=e.currentTarget.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)return;
      e.preventDefault();lastTouch.current=performance.now();onActivate();
    }} onClick={e=>{e.preventDefault();if(disabled||(e.detail>0&&performance.now()-lastTouch.current<800))return;onActivate();}}/>;
});
