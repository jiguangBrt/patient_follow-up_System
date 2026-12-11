import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
import test from "node:test";

const source=readFileSync(new URL("../src/patient_follow_up_system/web/patient-profile.js",import.meta.url),"utf8");
class Element {
  constructor(tag="div"){this.tag=tag;this.children=[];this.value="";this.textContent="";this.className="";this.disabled=false;this.checked=false;this.required=false;this.open=false;
    this.classList={contains:c=>this.className.split(" ").includes(c),add:c=>{this.classList.toggle(c,true);},remove:c=>{this.classList.toggle(c,false);},toggle:(c,on)=>{const names=new Set(this.className.split(" ").filter(Boolean));const add=on??!names.has(c);if(add)names.add(c);else names.delete(c);this.className=[...names].join(" ");}};
  }
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=[...children];}
  setAttribute(key,value){this[key]=value;}
  reportValidity(){return true;}
}
function all(root,predicate,output=[]){if(predicate(root))output.push(root);root.children.forEach(child=>all(child,predicate,output));return output;}
function field(root,label){const item=all(root,el=>el.tag==="label"&&el.children[0]?.textContent===label)[0];assert.ok(item,`missing field ${label}`);return item.children[1];}
function fixture(){
  return {
    initial:{recorded_on:"2026-05-01",version:null,status:"draft",basic:{display_name:"虚构患者",sex:"女",date_of_birth:"2000-05",phone:"13800000001",height_cm:170,weight_jin:130,ethnicity:"汉族",occupation:"职业",education:"文化程度"},lifestyle:{}},
    records:[],options:{ethnicities:Array.from({length:55},(_,index)=>`民族${index}`),diet:["清淡","其他"],drinking_frequencies:["几乎每天","每周3-5次","每周1-2次","每月1-2次","更少"]},
  };
}
const regions={provinces:[{code:"110000",name:"北京市",cities:[{code:"110000",name:"北京市",districts:[{code:"110101",name:"东城区"},{code:"110108",name:"海淀区"}]}]}]};
async function setup(permissions=["view","edit","review"]){
  const calls=[];let saved=null;let reloaded=0;let error=null;
  const sandbox={document:{createElement:tag=>new Element(tag)},AppPaths:{fetch:async()=>({ok:true,json:async()=>regions})},window:{}};
  vm.createContext(sandbox);vm.runInContext(source,sandbox);
  const api=async(path,options)=>{calls.push(path);saved=options;return {version:1};};
  const root=await sandbox.window.PatientProfile.render({patientId:7,data:fixture(),permissions,api,onSaved:async()=>{reloaded++;},onError:value=>{error=value;}});
  return {root,calls,getBody:()=>JSON.parse(saved.body),get reloaded(){return reloaded;},get error(){return error;}};
}

test("complete basic and lifestyle form saves a new version with derived age and cross-midnight sleep",async()=>{
  const context=await setup();const {root,calls,getBody}=context;
  assert.equal(field(root,"周岁（自动计算）").textContent,26);
  assert.equal(field(root,"BMI（kg/m²，自动计算）").textContent,"22.5");
  assert.equal(field(root,"区 / 县").required,false);
  field(root,"区 / 县").value="110108";
  field(root,"吸烟").value="当前吸烟";field(root,"吸烟").onchange();
  field(root,"每日吸烟支数").value="10";field(root,"吸烟年数（整数年）").value="5";
  field(root,"饮酒").value="偶尔";field(root,"饮酒").onchange();
  field(root,"饮酒频率").value="每周1-2次";field(root,"每次饮酒量（自由填写）").value="虚构量";field(root,"饮酒年数（整数年）").value="6";
  const other=all(root,el=>el.tag==="input"&&el.type==="checkbox"&&el.value==="其他")[0];other.checked=true;other.onchange();
  assert.equal(field(root,"其他饮食说明").required,true);field(root,"其他饮食说明").value="虚构说明";
  field(root,"睡眠质量").value="一般";field(root,"睡眠时长（小时，整数）").value="8";
  field(root,"通常入睡时间").value="23:30";field(root,"通常起床时间（可跨午夜）").value="06:30";
  await all(root,el=>el.tag==="form")[0].onsubmit({preventDefault(){}});
  assert.equal(context.error,null);assert.equal(context.reloaded,1);assert.deepEqual(calls,["/patients/7/profile-records"]);
  const body=getBody();assert.equal(body.basic.age,undefined);assert.equal(body.basic.bmi,undefined);
  assert.equal(body.basic.district_code,"110108");assert.equal(body.lifestyle.quit_smoking_month,null);
  assert.equal(body.lifestyle.diet_other,"虚构说明");assert.equal(body.lifestyle.sleep_start,"23:30");assert.equal(body.lifestyle.sleep_end,"06:30");
});

test("changing status disables and clears inapplicable followups and other diet text",async()=>{
  const {root}=await setup();
  const smoking=field(root,"吸烟");smoking.value="既往吸烟";smoking.onchange();field(root,"戒烟月份（YYYY-MM）").value="2025-01";
  smoking.value="从不";smoking.onchange();
  assert.equal(field(root,"戒烟月份（YYYY-MM）").value,"");assert.equal(field(root,"戒烟月份（YYYY-MM）").disabled,true);
  const drinking=field(root,"饮酒");drinking.value="近期戒酒";drinking.onchange();field(root,"戒酒月份（YYYY-MM）").value="2025-01";
  drinking.value="从不饮酒";drinking.onchange();assert.equal(field(root,"戒酒月份（YYYY-MM）").value,"");
  const other=all(root,el=>el.tag==="input"&&el.type==="checkbox"&&el.value==="其他")[0];other.checked=true;other.onchange();field(root,"其他饮食说明").value="临时";
  other.checked=false;other.onchange();assert.equal(field(root,"其他饮食说明").value,"");assert.equal(field(root,"其他饮食说明").disabled,true);
});

test("read-only account can inspect values but cannot edit or save",async()=>{
  const {root}=await setup(["view"]);
  const form=all(root,el=>el.tag==="form")[0];
  const save=all(form,el=>el.tag==="button"&&el.type==="submit")[0];
  assert.equal(save.disabled,true);assert.equal(field(root,"姓名（必填）").disabled,true);assert.equal(field(root,"吸烟").disabled,true);
});
