import React from 'react';

export const BRAND_NAME = 'NitiArc';
const logoSrc = import.meta.env.BASE_URL + 'nitiarc.svg';

export const BrandMark: React.FC<{className?:string;decorative?:boolean}> = ({className='',decorative=false}) => (
  <img src={logoSrc} alt={decorative?'':BRAND_NAME} aria-hidden={decorative||undefined} width={64} height={64}
    className={'shrink-0 object-contain '+className} data-testid="nitiarc-mark" />
);

/** The accessible wordmark uses our existing local typeface; the original image mark is a static SVG. */
export const BrandIdentity: React.FC<{large?:boolean;subtitle?:string;className?:string}> = ({large=false,subtitle='Paper research workspace',className=''}) => (
  <div className={'flex min-w-0 items-center '+(large?'gap-3 ':'gap-2.5 ')+className} data-testid="nitiarc-identity">
    <BrandMark decorative className={large?'h-14 w-14':'h-9 w-9'}/>
    <div className="min-w-0 leading-tight">
      <span className={'block font-extrabold tracking-tight text-slate-50 '+(large?'text-2xl':'text-lg')} data-testid="nitiarc-wordmark">Niti<span className="text-teal-300">Arc</span></span>
      {subtitle&&<span className={'block font-medium text-slate-400 '+(large?'mt-1 text-xs':'text-[10px]')}>{subtitle}</span>}
    </div>
  </div>
);
