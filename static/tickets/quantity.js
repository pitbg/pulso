const form = document.querySelector("[data-ticket-form]");
const quantities = Array.from(form?.querySelectorAll("[data-ticket-quantity]") ?? []);

if (quantities.length) {
  const maxTickets = Number(form.dataset.max);
  const controls = form.querySelectorAll("[data-quantity-step]");
  const totalRow = form.querySelector("[data-total-row]");
  const totalOutput = form.querySelector("[data-total]");
  const selectionError = form.querySelector("[data-selection-error]");
  const submitLabel = form.querySelector("[data-submit-label]");
  const currency = new Intl.NumberFormat("es-ES", { style: "currency", currency: "EUR" });

  function quantity(input) {
    return Math.max(0, Math.floor(input.valueAsNumber || 0));
  }

  function selectedCount() {
    return quantities.reduce((total, input) => total + quantity(input), 0);
  }

  function updateOrder() {
    const count = selectedCount();
    const cents = quantities.reduce((total, input) => total + quantity(input) * Number(input.dataset.price), 0);
    totalOutput.textContent = currency.format(cents / 100);
    submitLabel.textContent = !count ? "Continuar" : cents ? "Ir al pago" : "Reservar entradas";

    for (const control of controls) {
      const input = control.parentElement.querySelector("input");
      const adding = Number(control.dataset.quantityStep) > 0;
      control.disabled = adding
        ? count >= maxTickets || quantity(input) >= Number(input.max)
        : quantity(input) === 0;
    }
  }

  for (const control of controls) {
    control.hidden = false;
    control.addEventListener("click", () => {
      const input = control.parentElement.querySelector("input");
      input.value = quantity(input) + Number(control.dataset.quantityStep);
      selectionError.hidden = true;
      updateOrder();
    });
  }

  form.addEventListener("input", (event) => {
    if (event.target.matches("[data-ticket-quantity]")) {
      selectionError.hidden = true;
      updateOrder();
    }
  });

  form.addEventListener("submit", (event) => {
    const count = selectedCount();
    if (count < 1 || count > maxTickets) {
      event.preventDefault();
      selectionError.textContent = count < 1
        ? "Añade al menos una entrada para continuar."
        : `Puedes añadir hasta ${maxTickets} entradas por pedido.`;
      selectionError.hidden = false;
      quantities[0].focus();
    }
  });

  totalRow.hidden = false;
  updateOrder();
}
