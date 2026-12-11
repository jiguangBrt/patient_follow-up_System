(() => {
  const $ = id => document.getElementById(id);
  const role = AppSession.staffRole(), token = AppSession.require(role);
  const dialogIds = ["studentDialog", "grantDialog"];
  let students = [], grants = [];
  let creatingStudent = false, creatingGrant = false;
  const format = new Intl.DateTimeFormat("zh-CN", {timeZone:"Asia/Shanghai",dateStyle:"short",timeStyle:"short",hour12:false});
  const time = value => value ? format.format(new Date(value)) : "暂无记录";
  const localTime = date => new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16);
  const node = (tag,text) => {const el=document.createElement(tag);if(text!=null)el.textContent=text;return el;};
  function message(text,error=false) {$("message").textContent=text;$("message").className=`status ${error?"error":"success"}`;}
  function dialogError(id,text="") {$(id).textContent=text;$(id).classList.toggle("hidden",!text);}
  function closeModal(id) {if($(id).open)$(id).close();}
  function openModal(id) {dialogIds.filter(other=>other!==id).forEach(closeModal);if(!$(id).open)$(id).showModal();}
  async function api(path, options={}) {
    const response=await AppPaths.fetch(path,{...options,headers:{"Content-Type":"application/json",Authorization:`Bearer ${token}`}});
    const data=await response.json();
    if(!response.ok){if(response.status===401)AppSession.logout(role,true);throw new Error(typeof data.detail==="string"?data.detail:"请检查输入信息和时间范围。");}
    return data;
  }
  function action(text,callback) {
    const button=node("button",text);button.type="button";button.className="secondary";
    button.onclick=async()=>{button.disabled=true;try{await callback();}catch(error){message(error.message,true);}finally{button.disabled=false;}};
    return button;
  }
  function row(values) {
    const tr=node("tr");values.forEach(value=>{const td=node("td");if(typeof value==="string")td.textContent=value;else td.append(value);tr.append(td);});return tr;
  }
  function empty(body,count,text) {if(!body.children.length){const td=node("td",text);td.colSpan=count;td.className="team-empty";const tr=node("tr");tr.append(td);body.append(tr);}}
  function resetStudent() {
    $("studentForm").reset();$("studentConfirm").setCustomValidity("");dialogError("studentError");resetPasswordVisibility.forEach(reset=>reset?.());
  }
  function openStudent() {if(creatingStudent)return;resetStudent();openModal("studentDialog");$("studentName").focus();}
  function currentPermission(studentId) {return grants.find(g=>g.student_id===studentId&&g.scope==="doctor"&&["active","scheduled"].includes(g.state));}
  function permissionNames(grant) {return [grant.can_view?"查看":null,grant.can_edit?"录入":null,grant.can_review?"审核":null].filter(Boolean).join("、")||"未开启权限";}
  function periodState() {const permanent=$("grantPermanent").checked;$("grantPeriod").disabled=permanent;["grantStart","grantEnd"].forEach(id=>{$(id).disabled=permanent;$(id).required=!permanent;});}
  function viewState() {const view=$("grantView").checked;["grantEdit","grantReview"].forEach(id=>{if(!view)$(id).checked=false;$(id).disabled=!view;});}
  function openGrant(student) {
    if(creatingGrant||!student.is_active)return;
    $("grantForm").reset();dialogError("grantError");$("grantStudent").value=String(student.id);
    $("grantDialogTitle").textContent=`${student.display_name}的权限`;
    const current=currentPermission(student.id);
    $("grantStart").value=localTime(current?.starts_at?new Date(current.starts_at):new Date()).slice(0,10);
    $("grantEnd").value=localTime(current?.ends_at?new Date(new Date(current.ends_at).getTime()-1):new Date(Date.now()+30*86400000)).slice(0,10);
    $("grantPermanent").checked=current?.is_permanent??false;
    $("grantView").checked=current?.can_view??true;$("grantEdit").checked=current?.can_edit??false;$("grantReview").checked=current?.can_review??false;
    $("grantNote").value=current?.note||"";periodState();viewState();
    $("createGrantButton").disabled=false;openModal("grantDialog");$("grantView").focus();
  }

  async function load() {
    [students,grants]=await Promise.all([api("/doctor/students"),api("/doctor/student-permissions")]);
    $("studentCount").textContent=`${students.length} 人`;
    $("students").replaceChildren(...students.map(student=>{
      const operations=node("div");operations.className="team-actions";
      const assign=action("设置权限",()=>openGrant(student));assign.disabled=!student.is_active;assign.setAttribute("aria-haspopup","dialog");
      const toggle=action(student.is_active?"停用":"启用",async()=>{await api(`/doctor/students/${student.id}`,{method:"PATCH",body:JSON.stringify({is_active:!student.is_active})});await load();message("学生账号状态已更新。");});
      const reset=action("重置密码",()=>AppPassword.reset({token,path:`/doctor/students/${student.id}/password`,name:student.display_name,onSuccess:()=>message(`已重置${student.display_name}的密码，其旧登录状态已失效。`)}));
      if(student.is_active)toggle.classList.add("stop-student");operations.append(assign,reset,toggle);
      const state=node("span",student.is_active?"启用":"停用");state.className=`account-state ${student.is_active?"":"inactive"}`;
      const current=currentPermission(student.id);
      const summary=current?(current.state==="scheduled"?"尚未生效":permissionNames(current)):grants.some(g=>g.student_id===student.id&&g.state==="active")?"旧版患者授权":"未设置";
      return row([student.display_name,student.username,state,summary,time(student.last_login_at),operations]);
    }));
    empty($("students"),6,"暂无学生，点击右上角“新增学生”开通账号。");
  }
  const resetPasswordVisibility = [["studentPassword","showPassword"],["studentConfirm","showConfirm"]].map(([input,id])=>{
    $(input).oninput=()=>$("studentConfirm").setCustomValidity("");
    return AppPassword.bind($(input),$(id));
  });
  $("studentForm").onsubmit=async event=>{
    event.preventDefault();if(creatingStudent)return;dialogError("studentError");
    if($("studentPassword").value!==$("studentConfirm").value){$("studentConfirm").setCustomValidity("两次输入的密码不一致。");$("studentConfirm").reportValidity();return;}
    creatingStudent=true;$("createStudentButton").disabled=true;$("newStudent").disabled=true;
    try {
      const created=await api("/doctor/students",{method:"POST",body:JSON.stringify({display_name:$("studentName").value,password:$("studentPassword").value})});
      closeModal("studentDialog");resetStudent();message(`学生账号已开通：${created.username}。可在列表中查看账号并点击“设置权限”。`);await load();
    } catch(error) {$("studentDialog").open?dialogError("studentError",error.message):message(error.message,true);}
    finally {creatingStudent=false;$("createStudentButton").disabled=false;$("newStudent").disabled=false;}
  };
  $("grantForm").onsubmit=async event=>{
    event.preventDefault();if(creatingGrant)return;dialogError("grantError");creatingGrant=true;$("createGrantButton").disabled=true;
    try {
      const permanent=$("grantPermanent").checked;
      let start=null,end=null;
      if(!permanent){
        start=new Date($("grantStart").value+"T00:00:00");end=new Date($("grantEnd").value+"T00:00:00");end.setDate(end.getDate()+1);
        if(!Number.isFinite(start.getTime())||!Number.isFinite(end.getTime())||end<=start||end<=new Date())throw new Error("截止日期不能早于开始日期或已经到期。");
      }
      await api("/doctor/student-permissions",{method:"POST",body:JSON.stringify({student_id:Number($("grantStudent").value),note:$("grantNote").value,can_view:$("grantView").checked,can_edit:$("grantEdit").checked,can_review:$("grantReview").checked,is_permanent:permanent,starts_at:start?.toISOString()??null,ends_at:end?.toISOString()??null})});
      closeModal("grantDialog");message("学生权限已保存，适用于医生名下全部患者。");await load();
    } catch(error) {$("grantDialog").open?dialogError("grantError",error.message):message(error.message,true);}
    finally {creatingGrant=false;$("createGrantButton").disabled=false;}
  };
  document.querySelectorAll("[data-close]").forEach(button=>{button.onclick=()=>closeModal(button.dataset.close);});
  $("studentDialog").onclose=resetStudent;
  $("newStudent").onclick=openStudent;
  $("grantPermanent").onchange=periodState;$("grantView").onchange=viewState;
  $("refreshTeam").onclick=()=>load().catch(error=>message(error.message,true));
  $("changeOwnPassword").onclick=()=>AppPassword.change(token,role);
  $("logout").onclick=()=>AppSession.logout(role);
  async function init() {
    if(!token)return;
    try {const me=await api("/auth/me");if(me.role!=="doctor")throw new Error("只有医生可以开通学生账号和分配权限。");DoctorShell.setUser(me.display_name);await load();$("teamContent").classList.remove("hidden");}
    catch(error) {message(error.message,true);}
  }
  init();
})();
