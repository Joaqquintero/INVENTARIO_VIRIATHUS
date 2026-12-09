-- Borradores de «Alta manual» y «Editar ficha»: lo que se va escribiendo se guarda solo, por usuario,
-- para poder recuperarlo si la página se reinicia o la ventana se cierra sin guardar.
create table if not exists borradores_ficha (
  usuario     text not null,
  formulario  text not null,              -- 'alta' o 'edit_<modelo>'
  datos       jsonb not null,
  actualizado timestamptz not null default now(),
  primary key (usuario, formulario)
);
