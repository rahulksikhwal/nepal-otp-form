"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("details");
const phone = byId("phone");
const otp = byId("otp");
const send = byId("send-otp");
const verify = byId("verify-otp");
const submit = byId("submit");
const otpField = byId("otp-field");
const dialog = byId("pdf-dialog");
const download = byId("download");
const csrf = document.querySelector('meta[name="form-token"]').content;
const otpStatus = byId("otp-status");
const submitStatus = byId("submit-status");
const resendAt = new Map();
let currentPhone = "";
let verifiedPhone = "";
let requestedPhone = "";
let busy = false;
let pdfUrl;

function normalizedPhone(value) {
  let local = value.trim().replace(/[ ()-]/g, "");
  if (local.startsWith("+977")) local = local.slice(4);
  else if (local.length === 13 && local.startsWith("977")) local = local.slice(3);
  return /^9[0-9]{9}$/.test(local) ? local : "";
}

function status(element, message = "", error = false) {
  element.textContent = message;
  element.classList.toggle("error", error);
}

function render() {
  const remaining = Math.max(0, Math.ceil(((resendAt.get(currentPhone) || 0) - Date.now()) / 1000));
  const verified = !!currentPhone && verifiedPhone === currentPhone;
  send.disabled = busy || !currentPhone || verified || remaining > 0;
  send.textContent = verified ? "Verified" : remaining ? `Resend in ${remaining}s` : "Send OTP";
  otpField.hidden = !currentPhone || requestedPhone !== currentPhone || verified;
  verify.disabled = busy || !/^[0-9]{6}$/.test(otp.value);
  submit.disabled = busy || !verified || !form.checkValidity() ||
    !byId("name").value.trim() || !byId("address").value.trim();
}

form.addEventListener("input", () => {
  const number = normalizedPhone(phone.value);
  if (number !== currentPhone) {
    currentPhone = number;
    verifiedPhone = "";
    requestedPhone = "";
    otp.value = "";
    status(otpStatus);
  }
  status(submitStatus);
  render();
});
setInterval(render, 1000);
render();

async function post(path, data, expectsPdf = false) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Form-Token": csrf },
    body: JSON.stringify(data),
  });
  const contentType = response.headers.get("Content-Type") || "";
  if (response.ok && expectsPdf && contentType.includes("application/pdf")) return response.blob();
  if (contentType.includes("application/json")) {
    const result = await response.json();
    if (!response.ok || expectsPdf) {
      const error = new Error(result.error || "Please try again.");
      error.status = response.status;
      throw error;
    }
    return result;
  }
  throw new Error("The request could not be completed. Please try again.");
}

async function run(action, messageElement) {
  if (busy) return;
  busy = true;
  status(messageElement);
  render();
  try {
    await action();
  } catch (error) {
    status(messageElement, error.message, true);
  } finally {
    busy = false;
    render();
  }
}

send.addEventListener("click", () => run(async () => {
  const number = currentPhone;
  const result = await post("/api/otp/send", { phone: number });
  resendAt.set(number, Date.now() + result.resendAfter * 1000);
  if (number === currentPhone) {
    requestedPhone = number;
    otp.value = "";
    status(otpStatus, result.message);
    render();
    otp.focus();
  }
}, otpStatus));

verify.addEventListener("click", () => run(async () => {
  const number = currentPhone;
  const result = await post("/api/otp/verify", { phone: number, code: otp.value });
  if (number === currentPhone) {
    verifiedPhone = number;
    status(otpStatus, result.message);
  }
}, otpStatus));

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (submit.disabled) return;
  run(async () => {
    const payload = Object.fromEntries(new FormData(form));
    payload.phone = currentPhone;
    let pdf;
    try {
      pdf = await post("/api/submit", payload, true);
    } catch (error) {
      if (error.status === 403) {
        verifiedPhone = "";
        requestedPhone = "";
        otp.value = "";
        status(otpStatus);
      }
      throw error;
    }
    if (pdfUrl) URL.revokeObjectURL(pdfUrl);
    pdfUrl = URL.createObjectURL(pdf);
    download.href = pdfUrl;
    verifiedPhone = "";
    requestedPhone = "";
    otp.value = "";
    status(otpStatus);
    status(submitStatus, "Submitted. Save a copy of your PDF.");
    dialog.showModal();
  }, submitStatus);
});
