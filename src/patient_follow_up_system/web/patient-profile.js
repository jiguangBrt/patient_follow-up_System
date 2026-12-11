(() => {
  const node=(tag,text,className)=>{const el=document.createElement(tag);if(text!=null)el.textContent=text;if(className)el.className=className;return el;};
  let regionRequest=null;
  async function loadRegions(){
    if(!regionRequest)regionRequest=AppPaths.fetch("/static/regions.json",{cache:"force-cache"}).then(async response=>{if(!response.ok)throw new Error("地区选项暂时无法加载");return response.json();});
    return regionRequest;
  }
  function options(select,items,selected,unknown="未说明"){
    const unknownOption=node("option",unknown);unknownOption.value="";select.replaceChildren(unknownOption);
    items.forEach(item=>{const option=node("option",typeof item==="string"?item:item.name);option.value=typeof item==="string"?item:item.code;select.append(option);});
    select.value=selected||"";
    if(select.value!==(selected||""))select.value="";
  }
  function calculateAge(value,recordedOn){
    const birth=/^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(value);const record=/^(\d{4})-(\d{2})-(\d{2})$/.exec(recordedOn);
    if(!birth||!record)return null;
    const year=Number(birth[1]),month=Number(birth[2]),day=Number(birth[3]||1);
    const recordYear=Number(record[1]),recordMonth=Number(record[2]),recordDay=Number(record[3]);
    return recordYear-year-((recordMonth<month||(recordMonth===month&&recordDay<day))?1:0);
  }
  function calculateBmi(height,weight){
    if(height===null||weight===null)return null;
    return (weight/2/((height/100)**2)).toFixed(1);
  }
  function unknownName(){
    const now=new Date(),pad=value=>String(value).padStart(2,"0");
    return `未知用户_${now.getFullYear()}-${pad(now.getMonth()+1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
  }
  async function render({patientId,data,permissions,api,onSaved,onError}){
    const regionData=await loadRegions();
    const records=data.records||[],optionsData=data.options||{};
    const canEdit=permissions.includes("edit"),canReview=permissions.includes("review"),canSave=canEdit||canReview;
    let current=records[0]||data.initial;
    const root=node("section",null,"visit-module patient-profile-module");
    const heading=node("div",null,"visit-module-heading");heading.append(node("h2","基本信息与生活方式"),node("span",records.length?`${records.length} 个版本`:"尚未保存"));root.append(heading);
    const body=node("div",null,"record-content");root.append(body);
    const top=node("div","profile-record-tools","row");
    const history=node("select");history.setAttribute("aria-label","查看档案历史版本");
    records.forEach(record=>{const option=node("option",`第 ${record.version} 版 · ${record.recorded_on} · ${record.status==="confirmed"?"已核对":"草稿"}`);option.value=String(record.id);history.append(option);});
    if(!records.length){const option=node("option","新建首版");option.value="";history.append(option);}
    top.append(history);body.append(top);
    const provenance=node("p",null,"muted");body.append(provenance);
    const legacy=node("p","旧建档资料缺少新增必填项，请补全后保存。","profile-warning hidden");body.append(legacy);
    const form=node("form",null,"profile-form");body.append(form);
    const controls=[];
    function control(tag="input"){
      const el=node(tag);controls.push(el);return el;
    }
    function field(labelText,tag="input",className=""){
      const label=node("label",null,className);label.append(node("span",labelText));const input=control(tag);label.append(input);return {label,input};
    }
    function section(title){
      const section=node("section",null,"profile-section");section.append(node("h3",title));const grid=node("div",null,"profile-grid");section.append(grid);form.append(section);return grid;
    }
    function setInput(input,key,value){
      if(value!==undefined)input[key]=value;
    }
    const recordDate=field("档案记录日期");recordDate.input.type="date";recordDate.input.required=true;recordDate.label.classList.add("full-row");form.append(recordDate.label);
    const basic=section("基本信息");
    const name=field("姓名（必填）");name.input.required=true;name.input.maxLength=100;basic.append(name.label);
    const unknownButton=node("button","姓名未知，生成标记","secondary profile-unknown-button");unknownButton.type="button";unknownButton.disabled=!canSave;basic.append(unknownButton);
    const sex=field("性别","select");options(sex.input,["未说明","男","女"],"未说明","");basic.append(sex.label);
    const birth=field("出生日期（YYYY-MM 或 YYYY-MM-DD）");birth.input.required=true;birth.input.placeholder="例如 1980-05 或 1980-05-16";birth.input.setAttribute("pattern","\\d{4}-\\d{2}(-\\d{2})?");basic.append(birth.label);
    const phone=field("手机号（必填）");phone.input.type="tel";phone.input.required=true;phone.input.maxLength=30;basic.append(phone.label);
    const height=field("身高（cm，整数）");height.input.type="number";height.input.min="1";height.input.max="249";height.input.step="1";basic.append(height.label);
    const weight=field("体重（斤，整数）");weight.input.type="number";weight.input.min="1";weight.input.max="999";weight.input.step="1";basic.append(weight.label);
    const age=field("周岁（自动计算）","output");basic.append(age.label);
    const bmi=field("BMI（kg/m²，自动计算）","output");basic.append(bmi.label);
    const ethnicity=field("民族","select");options(ethnicity.input,["未说明",...(optionsData.ethnicities||[])],"未说明","");basic.append(ethnicity.label);
    const occupation=field("职业（自由填写）");occupation.input.maxLength=100;basic.append(occupation.label);
    const education=field("文化程度（自由填写）");education.input.maxLength=100;basic.append(education.label);
    const province=field("省 / 自治区 / 直辖市","select");const city=field("地市","select");const district=field("区 / 县","select");
    basic.append(province.label,city.label,district.label);
    const address=field("详细地址（选填）");address.input.maxLength=300;address.label.classList.add("full-row");basic.append(address.label);
    const calculationNote=node("p","年龄按档案记录日期计算周岁；仅有年月时按每月 1 日计算。身高或体重未填写时，BMI 保持未知。","muted full-row");basic.append(calculationNote);

    const lifestyle=section("生活方式");
    const smoking=field("吸烟","select");options(smoking.input,["未知/待确认","从不","既往吸烟","当前吸烟"],"未知/待确认","");lifestyle.append(smoking.label);
    const cigarettes=field("每日吸烟支数");cigarettes.input.type="number";cigarettes.input.min="1";cigarettes.input.step="1";lifestyle.append(cigarettes.label);
    const smokingYears=field("吸烟年数（整数年）");smokingYears.input.type="number";smokingYears.input.min="0";smokingYears.input.step="1";lifestyle.append(smokingYears.label);
    const quitSmoking=field("戒烟月份（YYYY-MM）");quitSmoking.input.placeholder="例如 2025-08";quitSmoking.input.setAttribute("pattern","\\d{4}-\\d{2}");lifestyle.append(quitSmoking.label);
    const drinking=field("饮酒","select");options(drinking.input,["未知/待确认","从不饮酒","近期戒酒","偶尔","经常"],"未知/待确认","");lifestyle.append(drinking.label);
    const frequency=field("饮酒频率","select");options(frequency.input,optionsData.drinking_frequencies||[],null);lifestyle.append(frequency.label);
    const alcohol=field("每次饮酒量（自由填写）");alcohol.input.maxLength=200;lifestyle.append(alcohol.label);
    const drinkingYears=field("饮酒年数（整数年）");drinkingYears.input.type="number";drinkingYears.input.min="0";drinkingYears.input.step="1";lifestyle.append(drinkingYears.label);
    const quitDrinking=field("戒酒月份（YYYY-MM）");quitDrinking.input.placeholder="例如 2025-08";quitDrinking.input.setAttribute("pattern","\\d{4}-\\d{2}");lifestyle.append(quitDrinking.label);
    const dietSection=node("fieldset",null,"profile-diet full-row");dietSection.append(node("legend","饮食习惯（多选；空值表示未知）"));const dietInputs=[];
    (optionsData.diet||[]).forEach(item=>{const label=node("label",null,"profile-check");const input=control("input");input.type="checkbox";input.value=item;label.append(input,node("span",item));dietSection.append(label);dietInputs.push(input);});lifestyle.append(dietSection);
    const dietOther=field("其他饮食说明");dietOther.input.maxLength=300;dietOther.label.classList.add("full-row");lifestyle.append(dietOther.label);
    const sleepQuality=field("睡眠质量","select");options(sleepQuality.input,["未知/待确认","质量佳","一般","差"],"未知/待确认","");lifestyle.append(sleepQuality.label);
    const sleepHours=field("睡眠时长（小时，整数）");sleepHours.input.type="number";sleepHours.input.min="0";sleepHours.input.max="24";sleepHours.input.step="1";lifestyle.append(sleepHours.label);
    const sleepStart=field("通常入睡时间");sleepStart.input.type="time";lifestyle.append(sleepStart.label);
    const sleepEnd=field("通常起床时间（可跨午夜）");sleepEnd.input.type="time";lifestyle.append(sleepEnd.label);

    const statusField=field("保存状态","select");
    if(canEdit){const option=node("option","保存为草稿");option.value="draft";statusField.input.append(option);}
    if(canReview){const option=node("option","核对并保存");option.value="confirmed";statusField.input.append(option);}
    statusField.input.value=canEdit?"draft":"confirmed";statusField.label.classList.add("full-row");form.append(statusField.label);
    const save=node("button","保存新版本");save.type="submit";save.disabled=!canSave;form.append(save);
    if(!canSave)form.append(node("p","当前账号仅可查看，不能修改档案。","muted full-row"));

    function syncRegion(provinceCode,cityCode,districtCode){
      options(province.input,regionData.provinces,provinceCode);
      const selectedProvince=regionData.provinces.find(item=>item.code===province.input.value);
      options(city.input,selectedProvince?.cities||[],cityCode);
      const selectedCity=selectedProvince?.cities.find(item=>item.code===city.input.value);
      options(district.input,selectedCity?.districts||[],districtCode);
      city.input.disabled=!canSave||!selectedProvince||!selectedProvince.cities.length;
      district.input.disabled=!canSave||!selectedCity||!selectedCity.districts.length;
      city.input.required=false;
      district.input.required=false;
    }
    function syncOne(item,allowed,required){
      item.label.classList.toggle("hidden",!allowed);item.input.required=Boolean(allowed&&required);item.input.disabled=!canSave||!allowed;
      if(!allowed)item.input.value="";
    }
    function syncLifestyle(){
      const smokingAllowed={cigarettes:["既往吸烟","当前吸烟"].includes(smoking.input.value),years:["既往吸烟","当前吸烟"].includes(smoking.input.value),quit:smoking.input.value==="既往吸烟"};
      syncOne(cigarettes,smokingAllowed.cigarettes,true);syncOne(smokingYears,smokingAllowed.years,true);syncOne(quitSmoking,smokingAllowed.quit,true);
      const drinkingAllowed={frequency:["近期戒酒","偶尔","经常"].includes(drinking.input.value),amount:["近期戒酒","偶尔","经常"].includes(drinking.input.value),years:["近期戒酒","偶尔","经常"].includes(drinking.input.value),quit:drinking.input.value==="近期戒酒"};
      syncOne(frequency,drinkingAllowed.frequency,true);syncOne(alcohol,drinkingAllowed.amount,true);syncOne(drinkingYears,drinkingAllowed.years,true);syncOne(quitDrinking,drinkingAllowed.quit,true);
      const other=dietInputs.some(input=>input.value==="其他"&&input.checked);dietOther.label.classList.toggle("hidden",!other);dietOther.input.required=other;dietOther.input.disabled=!canSave||!other;if(!other)dietOther.input.value="";
    }
    function updateDerived(){
      age.input.textContent=calculateAge(birth.input.value,recordDate.input.value)??"未知/待确认";
      bmi.input.textContent=calculateBmi(height.input.value===""?null:Number(height.input.value),weight.input.value===""?null:Number(weight.input.value))??"未知/待确认";
    }
    function updateProvenance(){
      legacy.classList.toggle("hidden",!current.legacy_incomplete);
      if(current.version==null){provenance.textContent="新建档案 · 来源：医护录入 · 保存后生成第 1 版";return;}
      const source=current.source==="intake"?`建档申请 #${current.intake_submission_id}（${current.operator_relationship||"填写人未说明"}）`:"医护录入";
      provenance.textContent=`第 ${current.version} 版 · 来源：${source} · 操作者 ID：${current.created_by_id??"未记录"} · ${current.status==="confirmed"?`已核对，核对人 ID：${current.confirmed_by_id??"未记录"}`:"草稿，待核对"}`;
    }
    function fill(record){
      current=record;const basicData=record.basic||{},life=record.lifestyle||{};
      history.value=record.id?String(record.id):"";
      recordDate.input.value=record.recorded_on||new Date().toISOString().slice(0,10);
      name.input.value=basicData.display_name||"";sex.input.value=basicData.sex||"未说明";birth.input.value=basicData.date_of_birth||"";phone.input.value=basicData.phone||"";
      height.input.value=basicData.height_cm??"";weight.input.value=basicData.weight_jin??"";ethnicity.input.value=basicData.ethnicity||"未说明";
      occupation.input.value=basicData.occupation||"";education.input.value=basicData.education||"";address.input.value=basicData.address_detail||"";
      if(record.version==null&&!basicData.province_code)syncRegion("110000","110000",null);else syncRegion(basicData.province_code,basicData.city_code,basicData.district_code);
      smoking.input.value=life.smoking||"未知/待确认";cigarettes.input.value=life.cigarettes_per_day??"";smokingYears.input.value=life.smoking_years??"";quitSmoking.input.value=life.quit_smoking_month||"";
      drinking.input.value=life.drinking||"未知/待确认";frequency.input.value=life.drinking_frequency||"";alcohol.input.value=life.alcohol_amount||"";drinkingYears.input.value=life.drinking_years??"";quitDrinking.input.value=life.quit_drinking_month||"";
      dietInputs.forEach(input=>{input.checked=(life.diet||[]).includes(input.value);input.disabled=!canSave;});dietOther.input.value=life.diet_other||"";
      sleepQuality.input.value=life.sleep_quality||"未知/待确认";sleepHours.input.value=life.sleep_hours??"";sleepStart.input.value=life.sleep_start||"";sleepEnd.input.value=life.sleep_end||"";
      controls.forEach(input=>{if(![city.input,district.input].includes(input))input.disabled=!canSave;});
      syncLifestyle();updateDerived();updateProvenance();
    }
    function nullable(input){return input.value===""?null:input.value;}
    function nullableNumber(input){return input.value===""?null:Number(input.value);}
    function read(){
      return {
        recorded_on:recordDate.input.value,
        basic:{display_name:name.input.value.trim(),sex:sex.input.value,date_of_birth:birth.input.value.trim(),phone:phone.input.value.trim(),height_cm:nullableNumber(height.input),weight_jin:nullableNumber(weight.input),ethnicity:ethnicity.input.value,province_code:nullable(province.input),city_code:nullable(city.input),district_code:nullable(district.input),address_detail:nullable(address.input),occupation:nullable(occupation.input),education:nullable(education.input)},
        lifestyle:{smoking:smoking.input.value,cigarettes_per_day:nullableNumber(cigarettes.input),smoking_years:nullableNumber(smokingYears.input),quit_smoking_month:nullable(quitSmoking.input),drinking:drinking.input.value,drinking_frequency:nullable(frequency.input),alcohol_amount:nullable(alcohol.input),drinking_years:nullableNumber(drinkingYears.input),quit_drinking_month:nullable(quitDrinking.input),diet:dietInputs.filter(input=>input.checked).map(input=>input.value),diet_other:nullable(dietOther.input),sleep_quality:sleepQuality.input.value,sleep_hours:nullableNumber(sleepHours.input),sleep_start:nullable(sleepStart.input),sleep_end:nullable(sleepEnd.input)},
        status:statusField.input.value,
        base_version:data.current_version??0,
      };
    }
    history.onchange=()=>fill(records.find(record=>String(record.id)===history.value)||data.initial);
    province.input.onchange=()=>syncRegion(province.input.value,null,null);city.input.onchange=()=>syncRegion(province.input.value,city.input.value,null);
    [smoking.input,drinking.input,...dietInputs].forEach(input=>{input.onchange=syncLifestyle;});
    [recordDate.input,birth.input,height.input,weight.input].forEach(input=>{input.oninput=updateDerived;});
    unknownButton.onclick=()=>{name.input.value=unknownName();};
    form.onsubmit=async event=>{
      event.preventDefault();if(!canSave||save.disabled)return;if(form.reportValidity&&!form.reportValidity())return;
      save.disabled=true;
      try {
        await api(`/patients/${patientId}/profile-records`,{method:"POST",body:JSON.stringify(read())});await onSaved();
      } catch(error) {
        if(error.status===409&&error.detail?.code==="possible_duplicate"&&window.confirm(`${error.message}\n确认这是不同患者并保留独立档案？`)){
          try{await api(`/patients/${patientId}/profile-records`,{method:"POST",body:JSON.stringify({...read(),duplicate_acknowledged:true})});await onSaved();return;}catch(retryError){onError(retryError);}
        }else onError(error);
        save.disabled=false;
      }
    };
    fill(current);
    return root;
  }
  window.PatientProfile={render,unknownName};
})();
