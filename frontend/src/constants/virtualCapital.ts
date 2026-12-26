// Fixed virtual INR starting capital for every new Strategy Lab/paper strategy.
export const VIRTUAL_CAPITAL_INR = 20000;
export const formatVirtualCapital = (capital: number) => `\u20b9${capital.toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;
