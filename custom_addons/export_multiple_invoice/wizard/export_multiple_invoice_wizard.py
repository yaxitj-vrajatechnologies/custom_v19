from odoo import fields, models, api
import io
import zipfile
import os

from odoo.exceptions import ValidationError


class ExportMultipleInvoice(models.TransientModel):
    _name = "export.multiple.invoice.wizard"
    _description = "Export Multiple Invoice"

    invoice_ids = fields.Many2many(
        comodel_name='account.move',
        string='Invoices',
        domain="[('move_type', 'in', ['in_invoice', 'out_invoice'])]"
    )

    @api.model
    def default_get(self, fields):
        res = super(ExportMultipleInvoice, self).default_get(fields)
        active_ids = self.env.context.get('active_ids')
        invoices = self.env['account.move'].browse(active_ids)
        res['invoice_ids'] = [(6, 0, invoices.ids)]
        return res

    # Action to trigger the export of selected invoices
    def action_export_multiple_invoice(self):
        if self.invoice_ids:
            return {
                'type': 'ir.actions.act_url',
                'url': '/download_zip/%d' % self.id,
                'target': 'self',
                # 'close': True
            }
        else:
            raise ValidationError("Invoice Not Selected !!")


    # This method used for creating the pdf files under the static/files
    def prepare_zip(self):
        # get module path
        module_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

        # join the path of files inside the static with the module path
        files_dir = os.path.join(module_path, 'static', 'files')

        # List to hold paths of generated PDF files
        pdf_file_paths = []

        # Iterate over selected invoices to generate PDF files
        for invoice in self.invoice_ids:
            # Render the invoice as a PDF using the report action
            pdf_content = self.env['ir.actions.report']._render_qweb_pdf(
                'account.account_invoices', invoice.id, data=None)

            # Extract the binary content of the PDF
            file_content = pdf_content[0]

            # Name the PDF file based on the invoice ID
            filename = f'{invoice.id}.pdf'

            # Full path for the PDF file
            file_path = os.path.join(files_dir, filename)

            # Write the PDF file to the specified directory and append path to list
            with open(file_path, 'wb') as pdf_file:
                pdf_file.write(file_content)
                pdf_file_paths.append(file_path)

        # If PDF files were generated, create a ZIP file
        if pdf_file_paths:
            zip_data = self.create_zip(pdf_file_paths)

            # Remove the file after adding it to the ZIP
            for pdf_file_path in pdf_file_paths:
                try:
                    os.remove(pdf_file_path)
                except OSError as e:
                    print(f"Error deleting file {pdf_file_path}: {e}")

            # Return the binary data of the ZIP file
            return zip_data
        else:
            # Return None if no files were created
            return None


    def create_zip(self, pdf_file_paths):
        zip_buffer = io.BytesIO()

        # Open a new ZIP file in the buffer
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            no = 1  # Initialize a counter for naming draft invoice files

            # Iterate over each PDF file path to add to the ZIP
            for pdf_path in pdf_file_paths:

                # Extract the invoice ID from the file name
                invoice_id = os.path.basename(pdf_path).replace('.pdf', '')

                # Fetch the invoice record
                invoice = self.env['account.move'].search([('id', '=', invoice_id)], limit=1)

                # Determine the invoice date, default is today's date if not set
                if not invoice.invoice_date:
                    date = date.today()
                else:
                    date = invoice.invoice_date

                year = date.year  # Get the year from date
                month = date.strftime("%B")  # Get the full month name

                # Determine the folder structure and file naming based on invoice type
                if invoice.move_type == 'in_invoice':
                    folder_name = f'Bill/{year}/{month}/'
                    draft_pdf_name = f'Bill_{date.strftime("%d_%m_%Y")}_{no}'
                    no = no + 1

                if invoice.move_type == 'out_invoice':
                    folder_name = f'Invoice/{year}/{month}/'
                    draft_pdf_name = f'Invoice_{date.strftime("%d_%m_%Y")}_{no}'
                    no = no + 1

                # for draft invoice set custom name either use invoice name
                if invoice.name != '/':
                    name = invoice.name
                else:
                    name = f'Draft_{draft_pdf_name}'

                invoice_pdf_name = name.replace('/', '_')

                zip_file.write(pdf_path,
                               os.path.join(folder_name, f'{invoice_pdf_name}.pdf'))  # Write each PDF to the folder

        zip_buffer.seek(0)  # Reset buffer position to the beginning
        return zip_buffer.getvalue()  # Return the binary content of the ZIP
