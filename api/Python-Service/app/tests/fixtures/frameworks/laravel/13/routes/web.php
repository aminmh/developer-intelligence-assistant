<?php

use App\Http\Controllers\AccountController;
use App\Http\Controllers\InvoiceController;
use App\Http\Controllers\OrderController;
use Illuminate\Support\Facades\Route;

Route::get('/', function () {
    return view('welcome');
});

// Guarded by route middleware.
Route::middleware('auth')->group(function () {
    Route::get('/account', [AccountController::class, 'show'])->name('account.show');
});

// Unguarded: a GET (warning) and a POST (error); destroy is guarded by a Gate call in the action.
Route::get('/orders', [OrderController::class, 'index'])->name('orders.index');
Route::post('/orders', [OrderController::class, 'store'])->name('orders.store');
Route::delete('/orders/{order}', [OrderController::class, 'destroy'])->name('orders.destroy');

// A resource route guarded by middleware.
Route::resource('invoices', InvoiceController::class)->only(['index', 'show'])->middleware('auth');
