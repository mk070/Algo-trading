import calendar from "./calendar.mjs";
import {sessionPlan,runSessionShadow} from "./session_shadow.mjs";
const [day,flag,extra]=process.argv.slice(2);
if(!day||extra||(flag!==undefined&&flag!=="--time-only")){
  console.error("Usage: node session_shadow_cli.mjs YYYY-MM-DD [--time-only]");
  process.exit(1);
}
try{
  if(flag!=="--time-only"){
    const plan=sessionPlan(day,calendar);
    console.log(JSON.stringify({...plan,evidence:"PLAN_ONLY_NO_ACTUAL_TIMING"},null,2));
  }else{
    const result=await runSessionShadow(day,{calendar,report:tick=>console.log(JSON.stringify(tick))});
    console.log(JSON.stringify({status:result.status,expected:result.expected,onTime:result.onTime,evidence:result.evidence}));
    if(result.status!=="SHADOW_FINISHED")process.exitCode=1;
  }
}catch{console.error("Invalid shadow session input. No external action.");process.exitCode=1;}
