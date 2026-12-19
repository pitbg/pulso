const cityPicker = document.querySelector('.city-picker select');
cityPicker.addEventListener('change', () => cityPicker.form.requestSubmit());
